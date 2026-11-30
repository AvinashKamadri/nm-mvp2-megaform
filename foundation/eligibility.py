"""The identical hard filters both MVPs must apply to every recommendation. Shared, identical in both repos.

A Verdict has three outcomes:
  eligible       eligible=True,  reasons=[],    needs_check=[]
  needs check    eligible=False, reasons=[],    needs_check=[...]  (something unknown must be confirmed)
  not eligible   eligible=False, reasons=[...]                     (a rule failed)
Unknown values never pass silently: they go to needs_check. Rules come from the snapshot tags (built and
reviewable in tools/build_snapshot.py); nothing here ranks or recommends.
"""
from dataclasses import dataclass, field
from datetime import date

from . import catalog

NOMINEE_TYPES = ("organization", "individual", "team", "product")
TECH_SEGMENTS = ("hardware", "services", "software", "other")
FEMALE = ("female", "woman", "women", "f")


@dataclass
class Nominee:
    nominee_type: str                     # organization | individual | team | product
    operates_in_usa: bool | None = None   # the nominee, or the person's / product's organization
    industry: str | None = None           # one of catalog.industries() (aliases accepted)
    employees: int | None = None          # of the nominee's organization
    sector: str | None = None             # business_products | business_services | consumer_products |
                                          # consumer_services | association_government_nonprofit
    gender: str | None = None
    age: int | None = None
    minority_owned: bool | None = None
    veteran_owned: bool | None = None
    student_run: bool | None = None
    today: date | None = None             # default: date.today()
    tech_segment: str | None = None       # NEW: hardware | services | software | other (tech_* categories)
    revenue_usd: int | None = None        # NEW: annual revenue (Company of the Year revenue bands)


@dataclass
class Verdict:
    eligible: bool
    reasons: list = field(default_factory=list)       # why it is not eligible
    needs_check: list = field(default_factory=list)   # what must be confirmed first

    @property
    def status(self) -> str:
        return "eligible" if self.eligible else "not_eligible" if self.reasons else "needs_check"


def _money(v):
    return f"${v / 1_000_000:g} million" if v >= 1_000_000 else f"${v:,}"


def _band_text(lo, hi, unit_one, unit_many, fmt=str):
    if lo is not None and hi is not None:
        return f"{fmt(lo)} to {fmt(hi)} {unit_many}" if unit_many else f"{fmt(lo)} to {fmt(hi)}"
    if hi is not None:
        return f"up to {fmt(hi)} {unit_many}".strip()
    if lo is not None:
        return f"{fmt(lo)} or more {unit_many}".strip()
    return f"any number of {unit_many}"


def _type_check(nominee, tags, reasons, needs):
    nt = nominee.nominee_type
    allowed = tags.get("nominee_types") or []
    if nt is None or nt == "":
        needs.append(f"Confirm what is being nominated (this category is for: {', '.join(allowed)}).")
        return
    nt = str(nt).lower()
    if nt not in NOMINEE_TYPES:
        raise ValueError(f"nominee_type must be one of {NOMINEE_TYPES}, not {nominee.nominee_type!r}")
    if nt not in allowed:
        reasons.append(f"This category is for {' or '.join(allowed)} nominees, not {nt}.")


def _industry_check(nominee, code, tags, reasons, needs):
    """Industry categories are matched within their own family's list (B01-B46, A01-A36, D01-D35): an industry
    the family offers but that differs fails; one the family does not offer needs the closest one chosen."""
    want = tags.get("industry")
    if not want:
        return
    if not nominee.industry:
        needs.append(f"Confirm the nominee's industry (this category is for {want}).")
        return
    got = catalog.canonical_industry(nominee.industry)
    family = catalog.industry_families().get(code[0]) or {}
    offered = family.get("industries") or catalog.industries()
    if got is None or got not in offered:
        where = f"The {family.get('label')} categories ({family.get('codes')})" if family else "These categories"
        needs.append(f"{where} do not offer the nominee's industry ({nominee.industry}); the closest industry they "
                     f"offer must be chosen (this category is for {want}).")
    elif got != want:
        reasons.append(f"This category is for the {want} industry; the nominee's industry is {nominee.industry}.")


def _size_check(nominee, tags, reasons, needs):
    band = tags.get("size_band")
    if band:
        lo, hi = band
        text = _band_text(lo, hi, "employee", "employees", lambda v: f"{v:,}")
        if nominee.employees is None:
            needs.append(f"Confirm the number of employees (this category is for {text}).")
        else:
            n = int(nominee.employees)
            if (lo is not None and n < lo) or (hi is not None and n > hi):
                reasons.append(f"This category is for organizations with {text}; the nominee has {n:,}.")
    rev = tags.get("revenue_band_usd")
    if rev:
        lo, hi = rev
        text = (f"revenue up to {_money(hi)}" if hi is not None else f"revenue over {_money(lo - 1)}")
        if nominee.revenue_usd is None:
            needs.append(f"Confirm annual revenue: this size band also requires {text} (published Company of the "
                         f"Year definition).")
        else:
            v = int(nominee.revenue_usd)
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                needs.append(f"Revenue {_money(v)} is outside this band's published {text}; the published bands "
                             f"leave gaps, so confirm the right size category with Stevie.")


def _sector_check(nominee, tags, reasons, needs):
    sec = tags.get("sector")
    if not sec:
        return
    if sec.startswith("tech_"):
        want = sec[5:]
        if not nominee.tech_segment:
            needs.append(f"Confirm the nominee's technology segment (this category is for {want}).")
        elif str(nominee.tech_segment).lower() != want:
            reasons.append(f"This category is for the {want} technology segment; the nominee's is "
                           f"{nominee.tech_segment}.")
        return
    label = sec.replace("_", " ").replace("association government nonprofit", "association, government or non-profit")
    if not nominee.sector:
        needs.append(f"Confirm the nominee's sector (this category is for {label}).")
    elif str(nominee.sector).lower() != sec:
        reasons.append(f"This category is for the {label} sector; the nominee's is "
                       f"{str(nominee.sector).replace('_', ' ')}.")


def _requires_check(nominee, tags, reasons, needs):
    req = tags.get("requires") or {}
    if "gender" in req:
        g = (nominee.gender or "").strip().lower()
        if not g:
            needs.append("Confirm the nominee is a woman (this category recognizes women).")
        elif g not in FEMALE:
            reasons.append("This category recognizes women.")
    if "age_under" in req:
        limit = int(req["age_under"])
        if nominee.age is None:
            needs.append(f"Confirm the nominee's age (this category is for people under {limit}).")
        elif int(nominee.age) >= limit:
            reasons.append(f"This category is for people under {limit}; the nominee is {nominee.age}.")
    for key, text in (("minority_owned", "majority owned by members of an ethnic minority"),
                      ("veteran_owned", "owned by veterans of the US Armed Forces"),
                      ("student_run", "run by current undergraduate university students")):
        if req.get(key):
            v = getattr(nominee, key)
            if v is None:
                needs.append(f"Confirm the business is {text}.")
            elif v is False:
                reasons.append(f"This category is for businesses {text}.")
    if "startup" in req:
        needs.append(f"Startup rule: {req['startup']}")


def check(nominee: Nominee, code: str, _final=None) -> Verdict:
    """Apply every hard filter of one pilot category to one nominee."""
    cat = catalog.get(code)
    tags = cat.tags
    reasons, needs = [], []
    today = nominee.today or date.today()
    final = _final or catalog.final_deadline()
    if today > final:
        reasons.append(f"Entries closed on {final:%B} {final.day}, {final.year} (final deadline).")
    if nominee.operates_in_usa is False:
        reasons.append("The nominee (or its organization) has no operations in the USA; the ABAs are open only to "
                       "organizations with operations in the USA.")
    elif nominee.operates_in_usa is None:
        needs.append("Confirm the nominee (or its organization) has operations in the USA.")
    _type_check(nominee, tags, reasons, needs)
    if str(nominee.nominee_type or "").lower() != "product":
        # Product categories carry no industry or size; a product in a non-product category already failed the type.
        _industry_check(nominee, cat.code, tags, reasons, needs)
        _size_check(nominee, tags, reasons, needs)
        _sector_check(nominee, tags, reasons, needs)
        _requires_check(nominee, tags, reasons, needs)
    return Verdict(eligible=not reasons and not needs, reasons=reasons, needs_check=needs)


def filter_codes(nominee: Nominee, codes=None) -> list:
    """[(code, Verdict)] for the given codes, or for all 525 pilot categories when codes is None."""
    final = catalog.final_deadline()
    codes = catalog.codes() if codes is None else list(codes)
    return [(c, check(nominee, c, _final=final)) for c in codes]
