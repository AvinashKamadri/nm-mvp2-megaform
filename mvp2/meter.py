"""Unlock meter, in plain code: answered questions -> fillable forms -> their categories ->
`foundation.eligibility` -> counts. Also the stage previews and the honest unlock nudges.
"""
import json
from functools import lru_cache

from foundation import catalog, eligibility

from . import fieldmap, questions

SIZE_WORDS = {"Small", "Medium", "Large"}


# ---- facts helpers -------------------------------------------------------------------------------
def answered(facts, qid):
    f = facts.get(qid)
    if not f or f.get("status") != "answered":
        return False
    v = f.get("value")
    return v not in (None, "", [], {})


def value(facts, qid, default=None):
    f = facts.get(qid)
    if not f or f.get("status") != "answered":
        return default
    return f.get("value", default)


def nominee_types(facts):
    types = list(value(facts, "opener") or [])
    if value(facts, "offer_product") is True and "product" not in types:
        types.append("product")
    if value(facts, "offer_other") is True and "organization" not in types:
        types.append("organization")
    return types


def fillable_forms(facts):
    """A form is fillable when every question it needs has an answer (optional ones never block)."""
    return [fid for fid in fieldmap.PILOT_FORMS if all(answered(facts, q) for q in fieldmap.needs(fid))]


def industry_choices():
    return [i for i in catalog.industries() if i not in SIZE_WORDS]


# ---- eligibility -----------------------------------------------------------------------------------
def _num(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _attrs(facts):
    usa = value(facts, "usa")
    gender = value(facts, "gender")
    return (
        usa if isinstance(usa, bool) else None,
        value(facts, "industry") or None,
        _num(value(facts, "employees")),
        value(facts, "sector") or None,
        gender if gender in ("female", "male") else None,
        _num(value(facts, "age")),
        value(facts, "tech_segment") or None,
        _num(value(facts, "revenue")),
    )


def make_nominee(ntype, attrs):
    usa, industry, employees, sector, gender, age, tech, revenue = attrs
    return eligibility.Nominee(nominee_type=ntype, operates_in_usa=usa, industry=industry, employees=employees,
                               sector=sector, gender=gender, age=age, tech_segment=tech, revenue_usd=revenue)


def verdict_status(v):
    if v is None:
        return "not_eligible"
    st = getattr(v, "status", None)
    if st in ("eligible", "needs_check", "not_eligible"):
        return st
    needs = list(getattr(v, "needs_check", None) or [])
    if v.eligible and not needs:
        return "eligible"
    if v.eligible or (needs and not (getattr(v, "reasons", None) or [])):
        return "needs_check"
    return "not_eligible"


_RANK = {"eligible": 2, "needs_check": 1, "not_eligible": 0}


@lru_cache(maxsize=256)
def _evaluate_cached(attrs, types):
    out = {}
    for c in catalog.categories():
        best = None
        for t in types:
            v = eligibility.check(make_nominee(t, attrs), c.code)
            st = verdict_status(v)
            cand = {"status": st, "type": t, "needs_check": list(v.needs_check or []),
                    "reasons": list(v.reasons or [])}
            if best is None or _RANK[st] > _RANK[best["status"]]:
                best = cand
        out[c.code] = best or {"status": "not_eligible", "type": None, "needs_check": [],
                               "reasons": ["no nominee type chosen yet"]}
    return out


def evaluate(facts, types=None):
    """code -> {status, type, needs_check, reasons} for all pilot categories (best over the nominee types)."""
    types = tuple(types if types is not None else nominee_types(facts))
    return _evaluate_cached(_attrs(facts), types)


def clear_cache():
    _evaluate_cached.cache_clear()


# ---- counts --------------------------------------------------------------------------------------
def _counts(codes, ev):
    e = sum(1 for c in codes if ev[c]["status"] == "eligible")
    n = sum(1 for c in codes if ev[c]["status"] == "needs_check")
    return {"raw": len(codes), "eligible": e, "needs_check": n}


def form_codes(form_id):
    return [c.code for c in catalog.categories(form=fieldmap.PILOT_FORMS[form_id])]


def meter(facts, types=None):
    ev = evaluate(facts, types)
    forms = fillable_forms(facts)
    by_form = {}
    for fid in fieldmap.PILOT_FORMS:
        cnt = _counts(form_codes(fid), ev)
        cnt.update(fillable=fid in forms, name=fieldmap.FORM_TITLE[fid])
        by_form[fid] = cnt
    codes = [c for fid in forms for c in form_codes(fid)]
    tot = _counts(codes, ev)
    tot.update(forms=forms, by_form=by_form, open=tot["eligible"] + tot["needs_check"])
    return tot


def stage_gain(facts, stage, types=None):
    """What a stage would add: categories on the stage's forms that are not fillable yet."""
    ev = evaluate(facts, types)
    done = set(fillable_forms(facts))
    forms = [f for f in questions.STAGE_FORMS.get(stage, []) if f not in done]
    codes = [c for f in forms for c in form_codes(f)]
    cnt = _counts(codes, ev)
    cnt["forms"] = forms
    cnt["questions"] = [q for q in questions.STAGE_QUESTIONS.get(stage, []) if not answered(facts, q)
                        and not questions.Q[q].optional]
    return cnt


def _n(n, word="category", plural="categories"):
    return f"{n:,} {word if n == 1 else plural}"


def preview_text(facts, stage, types=None):
    g = stage_gain(facts, stage, types)
    nq = len(g["questions"])
    if not nq or not g["forms"]:
        return ""
    topic = questions.STAGE_TOPIC_TEXT[stage]
    qword = "question" if nq == 1 else "questions"
    open_n = g["eligible"] + g["needs_check"]
    if open_n:
        nc = g["needs_check"]
        extra = f" ({nc:,} of them {'needs' if nc == 1 else 'need'} a quick check)" if nc else ""
        more = "more " if fillable_forms(facts) else ""
        noun = "category" if open_n == 1 else "categories"
        return f"{nq} {qword} {topic} open up {open_n:,} {more}{noun} you can enter{extra}."
    form = fieldmap.FORM_TITLE[g["forms"][0]]
    return (f"{nq} {qword} {topic} fill the {form} ({_n(g['raw'])}), but none of them fit this nominee. "
            f"Happy to skip them.")


def nudges(facts, declined=()):
    """Honest unlock nudges: only real gains, with the exact missing questions."""
    out = []
    types = nominee_types(facts)
    done = set(fillable_forms(facts))
    for fid in fieldmap.PILOT_FORMS:
        if fid in done:
            continue
        missing = [q for q in fieldmap.needs(fid) if not answered(facts, q)]
        hyp = list(types)
        if fid == 275 and "product" not in hyp:
            if "offer_product" in declined:
                continue
            hyp.append("product")
        if fid in (273, 288) and not ({"organization", "individual", "team"} & set(hyp)):
            if "offer_other" in declined:
                continue
            hyp.append("organization")
        ev = evaluate(facts, hyp)
        cnt = _counts(form_codes(fid), ev)
        gain = cnt["eligible"] + cnt["needs_check"]
        if not gain:
            continue
        names = ", ".join(_short(q) for q in missing)
        qword = "question" if len(missing) == 1 else "questions"
        amounts = sorted({catalog.fee(c)["amount"] for c in form_codes(fid)
                          if ev[c]["status"] in ("eligible", "needs_check")})
        lo, hi = amounts[0], amounts[-1]
        fee_text = (f"entry fee ${lo:,} each" if lo == hi else f"entry fees ${lo:,} to ${hi:,} each")
        out.append({"form_id": fid, "questions": missing, "gain": gain, "add_type": None if hyp == types else hyp[-1],
                    "fees": {"min": lo, "max": hi, "currency": "USD"},
                    "text": f"Answer {len(missing)} more {qword} ({names}) to open {_n(gain)} more on the "
                            f"{fieldmap.FORM_TITLE[fid]} ({fee_text}, from Stevie's fee list)."})
    out.sort(key=lambda n: -n["gain"])
    return out


SHORT = {"D1": "achievements", "D2": "accomplishment list", "C1": "history", "E1": "why it matters",
         "F1": "release date", "G1": "features", "G3": "market performance", "G4": "reception",
         "J2": "evidence note", "J1": "files and links"}


def _short(qid):
    return SHORT.get(qid, qid)


def snapshot_key(facts):
    """Cheap fingerprint of everything the meter depends on."""
    keep = {k: (v.get("status"), v.get("value")) for k, v in facts.items()}
    return json.dumps(keep, sort_keys=True, default=str)
