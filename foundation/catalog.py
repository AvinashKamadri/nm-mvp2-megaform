"""Pilot category catalog, entry fees and program facts from the frozen snapshot. Shared, identical in both repos.

Data only (no ranking, no wording). Fees come only from fee(); never show placeholder prices.

  catalog.categories("essay")      -> 184 Category objects
  catalog.get("B34b").tags.industry -> "Logistics & Supply Chain"   (tags also work as a dict)
  catalog.fee("P58", date(2026, 11, 26)) -> {"amount": 525, "currency": "USD", "period": "...", ...}
"""
import copy
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache

from . import config

FORMS = {"organization": 288, "essay": 273, "product_service": 275}


class Tags(dict):
    """Category tags; read as tags["industry"] or tags.industry."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None

    def __deepcopy__(self, memo):
        return Tags(copy.deepcopy(dict(self), memo))


@dataclass(frozen=True)
class Category:
    code: str
    name: str
    group: str
    form_id: int
    form: str                     # organization | essay | product_service
    description: str              # the website's own text for this category ("" when it has none)
    description_fallback: str     # set when description is empty/only a marker: sibling, family heading, or group intro
    group_intro: str              # the website group page intro (plain text)
    fee_tier: str
    tags: Tags = field(hash=False, compare=False)  # nominee_types, industry, size_band, revenue_band_usd, sector, requires
    site_group: str = ""
    live_category_id: int | None = None


def _load(name):
    return json.loads((config.SNAPSHOT_DIR / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=None)
def _data():
    cats = _load("categories.json")
    return {
        "cats": cats,
        "by_code": {c["code"]: c for c in cats},
        "by_lower": {c["code"].lower(): c for c in cats},
        "intros": _load("group_intros.json"),
        "fees": _load("fees.json"),
        "meta": _load("meta.json"),
    }


def _natural(code):
    m = re.match(r"([A-Z]+)(\d+)([a-z]*)$", code)
    return (m.group(1), int(m.group(2)), m.group(3)) if m else (code, 0, "")


def _make(c):
    d = _data()
    return Category(code=c["code"], name=c["name"], group=c["group"], form_id=int(c["form_id"]), form=c["form"],
                    description=c.get("description") or "", description_fallback=c.get("description_fallback") or "",
                    group_intro=d["intros"].get(c.get("site_group") or "", ""), fee_tier=c["fee_tier"],
                    tags=Tags(copy.deepcopy(c["tags"])), site_group=c.get("site_group") or "",
                    live_category_id=c.get("live_category_id"))


def categories(form: str | None = None) -> list:
    """All 525 pilot categories (natural code order), or those of one form."""
    if form is not None and form not in FORMS:
        raise ValueError(f"form must be one of {sorted(FORMS)} or None, not {form!r}")
    rows = [c for c in _data()["cats"] if form is None or c["form"] == form]
    return [_make(c) for c in sorted(rows, key=lambda c: _natural(c["code"]))]


def codes(form: str | None = None) -> list:
    return [c.code for c in categories(form)]


def get(code: str) -> Category:
    d = _data()
    c = d["by_code"].get(code) or d["by_lower"].get(str(code).lower())
    if c is None:
        raise KeyError(f"{code!r} is not one of the {len(d['cats'])} pilot categories")
    return _make(c)


def _as_date(on):
    if on is None:
        return date.today()
    if isinstance(on, datetime):
        return on.date()
    if isinstance(on, date):
        return on
    return date.fromisoformat(str(on)[:10])


def fee(code: str, on=None) -> dict:
    """Entry fee for one category on a submission date (default today), from ABA27EntryFees.pdf."""
    cat = get(code)
    fees = _data()["fees"]
    periods = fees["periods"]
    day = _as_date(on)
    idx = len(periods) - 1
    for i, p in enumerate(periods):
        if p.get("before") and date.fromisoformat(p["before"]) > day:
            idx = i
            break
    return {"amount": int(fees["tiers"][cat.fee_tier][idx]), "currency": fees.get("currency", "USD"),
            "period": periods[idx]["label"], "late_fee_included": idx == len(periods) - 1, "tier": cat.fee_tier}


def program() -> dict:
    """Eligibility period, deadlines, rules and sources."""
    return copy.deepcopy(_data()["meta"]["program"])


def final_deadline() -> date:
    p = _data()["meta"]["program"]
    return date.fromisoformat(p.get("final_deadline") or p["eligibility_period"]["end"])


def industries() -> list:
    """Canonical industry names (category tags use exactly these)."""
    return list(_data()["meta"]["industries"])


def industry_aliases() -> dict:
    return dict(_data()["meta"].get("industry_aliases") or {})


def canonical_industry(name: str | None) -> str | None:
    """Map an industry (any case, or an alias such as 'Education & Training') to its canonical name; None if unknown."""
    if not name:
        return None
    key = re.sub(r"\s+", " ", str(name)).strip().lower()
    for alias, canon in industry_aliases().items():
        if alias.lower() == key:
            return canon
    for ind in industries():
        if ind.lower() == key:
            return ind
    return None


@lru_cache(maxsize=None)
def _families():
    fams = _data()["meta"].get("industry_families")
    if not fams:  # older snapshots: derive the lists from the tags
        fams = {}
        for c in _data()["cats"]:
            if c["tags"].get("industry"):
                f = fams.setdefault(c["code"][0], {"label": c["code"][0], "codes": "", "industries": set()})
                f["industries"].add(c["tags"]["industry"])
        for f in fams.values():
            f["industries"] = sorted(f["industries"])
    return fams


def industry_families() -> dict:
    """{"B": {"label": "Company of the Year", "codes": "B01-B46", "industries": [...]}, "A": ..., "D": ...}"""
    return copy.deepcopy(_families())


def industry_family(code: str) -> str | None:
    """The industry family ("B", "A" or "D") of a category that carries an industry tag, else None."""
    c = get(code)
    return c.code[0] if c.tags.industry and c.code[0] in _families() else None


def family_industries(family: str) -> list:
    """The industries one family offers (each family has its own list)."""
    return list(_families().get(family, {}).get("industries", []))


def sectors() -> list:
    return list(_data()["meta"]["sectors"])


def tech_segments() -> list:
    return list(_data()["meta"].get("tech_segments") or [])


def group_intro(site_group: str) -> str:
    return _data()["intros"].get(site_group, "")


def snapshot_meta() -> dict:
    """Snapshot date, sources, counts, size bands and the assumptions still to confirm with Stevie."""
    return copy.deepcopy(_data()["meta"])
