"""Matching: eligible categories on fillable forms -> Gemini fit labels (Strong / Good / Possible + a
one-line reason, structured output, batched) -> poor fits hidden -> grouped by category group, with the
fee from `foundation.catalog.fee()` and "needs check" items shown as such. Never a score.
"""
import re
from concurrent.futures import ThreadPoolExecutor

from foundation import catalog, logs

from . import ai, meter, writer

BATCH = 30
FIT_ORDER = {"strong": 0, "good": 1, "possible": 2}
FIT_LABEL = {"strong": "Strong fit", "good": "Good fit", "possible": "Possible fit"}

SYSTEM = (
    "You match a nominee to Stevie Awards categories (The 2027 American Business Awards). The categories you "
    "see already passed the hard eligibility filters. For EACH category, judge how well the nominee's own "
    "answers support an entry: 'strong' = the answers directly show achievements this category honors; "
    "'good' = clearly relevant with some support; 'possible' = plausible but thin; 'poor' = not relevant, or "
    "it would need facts the nominee did not give. Give one plain reason (at most 20 words) that points to "
    "the nominee's facts. Never invent facts. Never give scores or chances of winning. Be honest: most "
    "categories are not strong fits.")

SCHEMA = {
    "type": "object",
    "properties": {"labels": {"type": "array", "items": {"type": "object", "properties": {
        "code": {"type": "string"},
        "fit": {"type": "string", "enum": ["strong", "good", "possible", "poor"]},
        "reason": {"type": "string"}}, "required": ["code", "fit", "reason"]}}},
    "required": ["labels"],
}

_STOP = set("""january february march april may june july august september october november december
industry industries result results years since first record leading leader leaders innovation innovative
employees employee organizations with than over under more most
a an and the of for in on to with by or at from as is are be best year award awards category
categories achievement achievements new our their its this that program programs other solution solutions
successful nominations nomination will describe one more your organization organizations since beginning
recognizes recognizing including include may applicable such etc must have has been which who what can
company companies business team teams department individual individuals product products service services
management executive professional of-the-year""".split())


def _tokens(t):
    return {w for w in re.findall(r"[a-z][a-z\-]{3,}", (t or "").lower()) if w not in _STOP}


def _heuristic(cat, facts_text, nominee):
    """Fallback labels when the model is unavailable (internal only, never shown as a number)."""
    ft = _tokens(facts_text)
    ct = _tokens(cat.name)          # the category's own name; descriptions are too wordy for word matching
    common = sorted(ft & ct)
    ind = cat.tags.get("industry")
    if ind and ind == nominee.get("industry"):
        return "good", f"Matches your industry ({ind}) and size."
    if len(common) >= 2:
        return "good", "Your answers mention " + " and ".join(common[:2]) + "."
    if len(common) == 1:
        return "possible", f"Your answers mention {common[0]}."
    if cat.tags.get("size_band") and not ind:
        return "possible", "Fits your organization's size; your answers would need to show overall success."
    return "poor", ""


def _desc(cat):
    d = (cat.description or getattr(cat, "description_fallback", "") or "").strip()
    return re.sub(r"\s+", " ", d)[:260]


def _label_batch(run_id, batch, profile):
    lines = "\n".join(f"- {c.code} | {c.name} | for: {angle} | {(_desc(c) or c.group)}" for c, angle in batch)
    prompt = (f"Nominee profile:\n{profile}\n\nCategories (code | name | nominee type | what it honors):\n{lines}\n\n"
              "Label every category. Reply as JSON.")
    d = ai.data(run_id, "matcher.fit", prompt, SCHEMA, system=SYSTEM)
    if not d:
        return None
    by_lower = {c.code.lower(): c.code for c, _ in batch}     # the model may change the case of a code
    out = {}
    for it in d.get("labels", []):
        code = by_lower.get((it.get("code") or "").strip().lower())
        fit = str(it.get("fit") or "").strip().lower()
        if code and fit in ("strong", "good", "possible", "poor"):
            out[code] = (fit, (it.get("reason") or "").strip()[:200])
    return out


def profile_text(facts, entry):
    types = meter.nominee_types(facts)
    parts = [f"Nominee: {entry.get('name') or entry.get('organization_name')}; kinds: {', '.join(types)}",
             f"Organization: {entry.get('organization_name', '')}; {entry.get('organization_description', '')}",
             f"Industry: {meter.value(facts, 'industry') or 'not given'}; employees: "
             f"{meter.value(facts, 'employees') or 'not given'}; sector: {meter.value(facts, 'sector') or 'not given'}"]
    for k in ("team_name", "product_name", "person_name"):
        if entry.get(k):
            parts.append(f"{k.replace('_', ' ').capitalize()}: {entry[k]}")
    answers = {q: meter.value(facts, q) for q in ("D1", "D2", "C1", "E1", "F1", "G1", "G3", "G4")
               if meter.answered(facts, q)}
    return "\n".join(parts) + "\n\n" + ai.facts_block(answers)


def match(run_id, facts, entry, on=None):
    """Returns {count, groups:[{group, items}], hidden, fallback, nudges}."""
    ev = meter.evaluate(facts)
    forms = meter.fillable_forms(facts)
    cands = []
    for fid in forms:
        for code in meter.form_codes(fid):
            e = ev[code]
            if e["status"] in ("eligible", "needs_check"):
                cands.append((catalog.get(code), e))
    profile = profile_text(facts, entry)
    labels, fallback = {}, False
    batches = [cands[i:i + BATCH] for i in range(0, len(cands), BATCH)]
    if batches:
        with ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(lambda b: _label_batch(run_id, [(c, e["type"]) for c, e in b], profile), batches))
        missing = 0
        for b, res in zip(batches, results):
            if res is None:
                fallback = True
            for c, e in b:
                if res and c.code in res:
                    labels[c.code] = res[c.code]
                elif res is not None:
                    missing += 1
        if missing:   # the model skipped some codes: those get word-match labels, and the screen says so
            fallback = True
            logs.log("events", run_id, "matcher_missing_codes", missing=missing, total=len(cands))
    facts_text = profile
    nominee = {"industry": meter.value(facts, "industry")}
    items, hidden = [], 0
    for c, e in cands:
        fit, reason = labels.get(c.code) or _heuristic(c, facts_text, nominee)
        if fit == "poor":
            hidden += 1
            continue
        fee = catalog.fee(c.code, on=on) if on else catalog.fee(c.code)
        items.append({
            "code": c.code, "name": c.name, "group": c.group, "form_id": c.form_id,
            "fit": fit, "fit_label": FIT_LABEL[fit], "reason": reason or FIT_LABEL[fit],
            "fee": fee, "eligibility": e["status"], "needs_check": e["needs_check"], "angle": e["type"],
            "nominee_name": writer.nominee_name(entry, e["type"]),
            "angle_differs": e["type"] != entry.get("primary_type"),
        })
    groups = {}
    for it in items:
        groups.setdefault(it["group"], []).append(it)
    out_groups = []
    for g, its in groups.items():
        its.sort(key=lambda x: (FIT_ORDER[x["fit"]], x["eligibility"] != "eligible", x["code"]))
        out_groups.append({"group": g, "items": its, "strong": sum(1 for x in its if x["fit"] == "strong")})
    out_groups.sort(key=lambda g: (-g["strong"], FIT_ORDER[g["items"][0]["fit"]], -len(g["items"]), g["group"]))
    return {"count": len(items), "groups": out_groups, "hidden": hidden, "fallback": fallback,
            "strong": sum(1 for x in items if x["fit"] == "strong")}
