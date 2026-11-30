"""Build the frozen ABA 2027 pilot snapshot used by BOTH MVPs (run once; output is committed).

Sources:
  - Live Stevie catalog copy (read-only copy taken 2026-11-24): categories, groups, the 3 pilot forms.
  - Stevie website source (StevieAwards/Stevie-Awards-CloudCannon, branch aba-new-template): per-category
    descriptions, group intros and published rules (size bands, startup rule). Fetched read-only with `gh`.
  - ABA27EntryFees.pdf (fee tiers, transcribed below) and the ABA FAQ / entry-preparation pages.

Every tagging rule lives in this file so it can be reviewed in one place; the eligibility service only
reads the output. Usage (from a repo root):
    .venv/Scripts/python -m foundation.tools.build_snapshot [path-to-stevie-live-catalog]
"""
import base64
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from foundation import config

SRC = Path(sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
    "NM_CATALOG_SRC", r"C:\Users\avina\claude-wt\stevie-live-catalog"))
OUT = config.SNAPSHOT_DIR
SNAPSHOT_DATE = "2026-11-26"
PILOT_FORMS = {288: "organization", 273: "essay", 275: "product_service"}
EXPECTED_COUNTS = {"organization": 205, "essay": 184, "product_service": 136}
SITE_REPO, SITE_BRANCH = "StevieAwards/Stevie-Awards-CloudCannon", "aba-new-template"

PROGRAM = {
    "abbr": "ABA",
    "name": "The 2027 American Business Awards",
    "edition": 2027,
    "eligibility_period": {"start": "2025-01-01", "end": "2027-03-11"},
    "final_deadline": "2027-03-11",
    "deadlines": [
        {"date": "2026-11-18", "kind": "first_early_bird"},
        {"date": "2027-01-11", "kind": "second_early_bird", "note": "FAQ date; the fee PDF uses 'before December 18' for the second price step. Confirm with Stevie."},
        {"date": "2027-02-10", "kind": "primary"},
        {"date": "2027-03-11", "kind": "final", "note": "late fee $55 per entry"},
    ],
    "rules": {
        "nominee": "Any organization or person in the United States can be nominated.",
        "program_scope": "Open to all organizations with operations in the USA.",
        "submitter": "Any person, group, or organization may submit entries.",
        "hard_filter": "The NOMINEE (organization, or the person's organization) must have operations in the USA. The submitter's location does not matter.",
    },
    "sources": [
        "https://aba.stevieawards.com/about/faq/",
        "https://aba.stevieawards.com/Enter/entry-preparation-tips",
        "https://aba.stevieawards.com/Enter/entry-fees",
        "https://blog.stevieawards.com/hubfs/ABA27/ABA27EntryFees.pdf",
    ],
}

# Fee tiers from ABA27EntryFees.pdf: price per entry by submission date.
FEE_PERIODS = [  # submitted before (exclusive) -> column
    {"before": "2026-11-19", "label": "Submitted before November 19"},
    {"before": "2026-12-18", "label": "Submitted before December 18"},
    {"before": "2027-02-11", "label": "Submitted before February 11"},
    {"before": None, "label": "Submitted after February 10 (includes $55 late fee)"},
]
TIERS = {"T490": [490, 525, 570, 625], "T325": [325, 360, 405, 460], "T255": [255, 290, 335, 390],
         "FREE": [0, 0, 0, 55]}


def fee_tier(code, name):
    n = name.lower()
    c = code.upper()
    num = int(re.match(r"[A-Z]+(\d+)", c).group(1)) if re.match(r"[A-Z]+\d+", c) else -1
    if c.startswith("B"):
        if num == 48 or 56 <= num <= 58:
            return "FREE"
        return "T490"
    if c.startswith("A") and 1 <= num <= 44:
        return "T325"
    if c.startswith("D"):
        return "T490" if num == 40 else "T325"
    if c.startswith("Q"):
        return "T325" if num <= 4 else "T490"
    if c.startswith("J"):
        return "T255" if num == 5 else "T490"
    if c.startswith("K"):
        return "T255" if num == 9 else "FREE" if num == 10 else "T490"
    if c.startswith("L"):
        return "T255" if num == 8 else "T490"
    if c.startswith("N"):
        # The PDF says "N05 Technology Executive" and "N06 Technical Professional"; the live catalog
        # codes those two N02 and N01. Matched by NAME here; confirm with Stevie.
        if "technology executive" in n:
            return "T255"
        if "technical professional" in n:
            return "FREE"
        return "T490"
    if c.startswith("R"):
        return "FREE" if num == 3 else "T490"
    if c.startswith("U"):
        return "T255" if num == 3 else "T490"
    if c.startswith("W"):
        if num == 3:
            return "FREE" if c.endswith("E") else "T255"
        return "T490"
    if c.startswith("M") or c.startswith("P") or c.startswith("S"):
        return "T490"
    return "T490"


# ---------- eligibility tags (reviewable rules; the eligibility service only reads the output) ----------

# Categories whose names carry an industry: B01-B46 "<Industry> - Small|Medium|Large",
# A01-A36 "Achievement in Management - <Industry>[ - <size>]", D01-D35 "Best Entrepreneur - <Industry>[ - <size>]".
INDUSTRY_FAMILIES = {"B": 46, "A": 36, "D": 35}
INDUSTRY_SIZE_SUFFIX = re.compile(r" - (?:Up to 100 Employees|100 or More Employees)$")
# Spellings that differ between families. Canonical = the Company of the Year (B) spelling, so one
# nominee industry matches all three families. Reviewable; confirm with Stevie.
INDUSTRY_ALIASES = {
    "Education & Training": "Education & EdTech",
    "Non-Profit Organizations": "Non-Profit or Government Organizations",
}

# Company of the Year size bands, as published on the ABA website (company-organization-categories page):
#   Small (<= 50 employees and revenue <= $10 million), Medium-size (<= 250 employees and revenue <= $50 million),
#   Large (> 250 employees and revenue > $50 million).
# Employees decide the band (exclusive tiers); revenue is recorded so eligibility can flag it for a check.
COMPANY_SIZE_BANDS = {
    "Small": {"employees": [1, 50], "revenue_usd": [None, 10_000_000],
              "text": "Small (≤ 50 employees and revenue ≤ $10 million)"},
    "Medium": {"employees": [51, 250], "revenue_usd": [None, 50_000_000],
               "text": "Medium-size (≤ 250 employees and revenue ≤ $50 million)"},
    "Large": {"employees": [251, None], "revenue_usd": [50_000_001, None],
              "text": "Large (> 250 employees and revenue > $50 million)"},
}

# Nominee-type corrections taken from the website text (base code -> types).
NOMINEE_TYPE_OVERRIDES = {
    "B48": ["organization", "team", "individual"],  # "by an organization or an individual"
    "B51": ["organization", "team", "individual"],  # "by an organization or an individual"
    "B54": ["organization", "team", "individual"],  # "by an organization or an individual"
    "U16": ["organization"],  # "Recognizes organizations that have demonstrated that sustainability is ..."
}

# Startup rules as published on the website (base code -> rule). Startup is always a needs-check item.
STARTUP_RULES = {
    "B56": "For companies that began operations since January 1, 2024 (website). Confirm the founding date.",
    "B58": "For companies that began operations since January 1, 2024 (website). Confirm the founding date.",
}
STARTUP_RULE_DEFAULT = ("No startup age rule is published for this category (B56/B58 use: began operations "
                        "since January 1, 2024). Confirm with Stevie.")

SECTOR_PATTERNS = (
    ("business_products", r"business products?"),
    ("business_services", r"business services?"),
    ("consumer_products", r"consumer products?"),
    ("consumer_services", r"consumer services?"),
    ("association_government_nonprofit", r"association, government or non-?profit"),
)
SECTORS = [k for k, _ in SECTOR_PATTERNS] + ["tech_hardware", "tech_services", "tech_software", "tech_other"]
TECH_SEGMENTS = ["hardware", "services", "software", "other"]


def base_code(code):
    return re.sub(r"[a-z]$", "", code)


def family_number(code):
    m = re.match(r"([A-Z])(\d+)[a-z]?$", code)
    return (m.group(1), int(m.group(2))) if m else (None, None)


def nominee_types(code, name, group, form):
    n = name.lower()
    if form == "product_service":
        return ["product"]
    if base_code(code) in NOMINEE_TYPE_OVERRIDES:
        return list(NOMINEE_TYPE_OVERRIDES[base_code(code)])
    if re.search(r"executive of the year|leader of the year|professional of the year|individual of the year|"
                 r"innovator of the year|rising star|entrepreneur|emerging leader|lifetime achievement|maverick|"
                 r"woman of the year|women in ai|climate hero|staffer|thought leader of the year|people & culture leader|"
                 r"transformation leader|tech innovator", n) and "founding team" not in n:
        return ["individual"]
    if "achievement in management" in n:
        return ["individual", "team"]
    if "founding team" in n:
        return ["team"]
    if re.search(r"department of the year|team of the year", n):
        return ["team"]
    if group.startswith("Company / Organization") or re.search(r"company of the year|startup|agency of the year|business of the year", n):
        return ["organization"]
    return ["organization", "team"]


def industry_label(code, name):
    """The industry exactly as the category name prints it (None outside the industry families)."""
    fam, num = family_number(code)
    if fam not in INDUSTRY_FAMILIES or num > INDUSTRY_FAMILIES[fam]:
        return None
    if fam == "B":
        m = re.match(r"(.+) - (?:Small|Medium|Large)$", name)
        return m.group(1).strip() if m else None
    if " - " not in name:
        return None
    return INDUSTRY_SIZE_SUFFIX.sub("", name.split(" - ", 1)[1]).strip() or None


def industry_of(code, name):
    label = industry_label(code, name)
    return INDUSTRY_ALIASES.get(label, label) if label else None


def company_size(code, name):
    """'Small' | 'Medium' | 'Large' for the Company of the Year industry categories (B01-B46)."""
    fam, num = family_number(code)
    if fam == "B" and num <= INDUSTRY_FAMILIES["B"]:
        m = re.search(r" - (Small|Medium|Large)$", name)
        return m.group(1) if m else None
    return None


def size_band(code, name):
    """[min_employees, max_employees] (inclusive; None = open) or None."""
    tier = company_size(code, name)
    if tier:
        return list(COMPANY_SIZE_BANDS[tier]["employees"])
    m = re.search(r"(?:Up to|With Up to) ([\d,]+) Employees", name)
    if m:
        hi = int(m.group(1).replace(",", ""))
        lo = {100: 1, 1000: 101, 2500: 101}.get(hi, 1)
        return [lo, hi]
    m = re.search(r"([\d,]+) or (?:More|more) Employees|More Than ([\d,]+) Employees", name)
    if m:
        v = int(next(g for g in m.groups() if g).replace(",", ""))
        return [v + 1 if "More Than" in name else v, None]
    return None


def revenue_band(code, name):
    tier = company_size(code, name)
    return list(COMPANY_SIZE_BANDS[tier]["revenue_usd"]) if tier else None


def sector_of(name, industry):
    if industry:  # "... - Consumer Services" in an industry family is the industry, not a sector
        return None
    n = name.lower()
    for key, pat in SECTOR_PATTERNS:
        if re.search(r" - " + pat + r"(?: industries)?$", n):
            return key
    m = re.search(r" - (hardware/peripherals|services|software|other)$", n)
    if m and ("tech innovator" in n or "tech startup" in n):
        return "tech_" + m.group(1).split("/")[0]
    return None


def attributes_required(code, name):
    n = name.lower()
    req = {}
    if re.search(r"female|woman of the year|women in ai", n):
        req["gender"] = "female"
    if "under 35" in n:
        req["age_under"] = 35
    if "minority-owned" in n:
        req["minority_owned"] = True
    if "veteran-owned" in n:
        req["veteran_owned"] = True
    if "student-run" in n:
        req["student_run"] = True
    if "startup" in n:
        req["startup"] = STARTUP_RULES.get(base_code(code), STARTUP_RULE_DEFAULT)
    return req


# ---------- website text ----------
def decode_text(raw):
    """UTF-8, with stray Windows-1252 bytes (smart quotes pasted into the CMS) repaired, never U+FFFD."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("utf-8", "surrogateescape")
        return re.sub(r"[\udc80-\udcff]",
                      lambda m: bytes([ord(m.group()) - 0xDC00]).decode("cp1252", "replace").replace("\ufffd", "'"),
                      s)


def gh_get(path):
    tok = subprocess.run(["gh", "auth", "token", "-u", "StevieAwards"], capture_output=True, text=True).stdout.strip()
    env = dict(os.environ, GH_TOKEN=tok)
    r = subprocess.run(["gh", "api", f"repos/{SITE_REPO}/contents/{path}?ref={SITE_BRANCH}"], capture_output=True,
                       text=True, env=env, encoding="utf-8")
    if r.returncode:
        return None
    return decode_text(base64.b64decode(json.loads(r.stdout)["content"]))


def clean(t):
    """Website MDX -> markdown-ish text (front matter, HTML tags and entities removed)."""
    t = t.split("---", 2)[-1]
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\ufffd", "'")
    t = t.replace("\\", "").replace("** **", " ")
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def plain(t):
    """Markdown-ish text -> plain text (links, headings, bold/italic markers removed)."""
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"^[ \t]*#{1,6}[ \t]*", "", t, flags=re.M)
    t = re.sub(r"^[ \t]*\*[ \t]+", "- ", t, flags=re.M)
    t = t.replace("**", "")
    t = re.sub(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])", r"\1", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


CODE_RE = r"[A-Z]\d{2,3}[a-z]?"
# "B01. **Name** rest" or "**L02. Name** rest"
CAT_START = re.compile(rf"^[ \t]*(?:\*\*(?P<c1>{CODE_RE})\.?[ \t]+(?P<n1>.+?)\*\*|(?P<c2>{CODE_RE})\.?[ \t]*\*\*(?P<n2>.+?)\*\*)"
                       rf"(?P<rest>.*)$", re.M)
SECTION_BREAK = re.compile(r"^[ \t]*(?:#{1,6}[ \t]|\*\*)")  # a heading or a bold-led line ends a description


def parse_descriptions(text):
    """Return ({code: description}, intro_markdown) for one website group page."""
    out = {}
    starts = list(CAT_START.finditer(text))
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        lines = [m.group("rest")]
        for line in text[m.end():end].split("\n")[1:]:
            if SECTION_BREAK.match(line):
                break
            lines.append(line)
        desc = re.sub(r"\s+", " ", plain("\n".join(lines))).strip()
        desc = re.sub(r"^[\s:.\-–—]+", "", desc).strip()
        out[m.group("c1") or m.group("c2")] = desc
    intro = text[: starts[0].start()] if starts else text
    return out, re.sub(r"\n{3,}", "\n\n", intro).strip()


VARIANT_ITEM = re.compile(r"(?:^|\s)[a-h]\.\s")


def is_substantive(desc):
    """False for empty text, a bare '(New for 2027)' marker, or only the variant list ('a. Up to 100 Employees b. ...')."""
    d = re.sub(r"\(New for \d{4}\)", "", desc or "").strip(" :.")
    if not d:
        return False
    items = [x.strip() for x in VARIANT_ITEM.split(" " + d) if x.strip()]
    if len(items) >= 2 and VARIANT_ITEM.match(" " + d) and all(len(x) <= 60 and "." not in x for x in items):
        return False
    return True


# The heading paragraph that introduces an industry family on its group page (the family's "base category").
FAMILY_BASES = {"B": "Company of the Year", "A": "Achievement in Management", "D": "Best Entrepreneur"}


def family_base_text(code, intro_md):
    fam, num = family_number(code)
    if fam not in FAMILY_BASES or num > INDUSTRY_FAMILIES[fam]:
        return ""
    i = intro_md.find("**" + FAMILY_BASES[fam] + "**")
    return plain(intro_md[i:]) if i >= 0 else ""


def first_paragraph(intro_plain):
    p = (intro_plain or "").split("\n\n")[0]
    cut = p.find("Nominations that won")
    return (p[:cut] if cut > 0 else p).strip()


def norm_group(s):
    return re.sub(r"\s*/\s*", "/", re.sub(r"\s+", " ", s.lower())).strip()


def site_group_for(catalog_group, site_groups):
    """Map a catalog group name to the website group name ('Company / Organization Categories' ->
    'Company/Organization Categories'; 'New Product ... - Technology Solution Categories' -> its page)."""
    by_norm = {norm_group(g): g for g in site_groups}
    for cand in (catalog_group, catalog_group.split(" - ")[0]):
        if norm_group(cand) in by_norm:
            return by_norm[norm_group(cand)]
    for k, g in by_norm.items():
        if norm_group(catalog_group).startswith(k):
            return g
    return None


def main():
    live = SRC / "live"
    cats = json.load(open(live / "categories.json", encoding="utf-8"))
    groups = {g["id"]: g["name"] for g in json.load(open(live / "category_groups.json", encoding="utf-8"))}
    forms = {f["id"]: f for f in json.load(open(live / "nomination_forms_all.json", encoding="utf-8"))}
    site = json.load(open(SRC / "site" / "site_categories.json", encoding="utf-8"))["ABA"]["groups"]

    descs, intros_md = {}, {}
    for g in site:
        if not g["categories"]:
            continue
        raw = gh_get(g["file"])
        if not raw:
            raise SystemExit(f"could not fetch {g['file']} (gh auth for StevieAwards?)")
        d, intro = parse_descriptions(clean(raw))
        descs.update(d)
        intros_md[g["group"]] = intro
    intros = {k: plain(v) for k, v in intros_md.items()}
    print(f"descriptions: {len(descs)} codes from {len(intros)} website groups")

    pilot = []
    for c in cats:
        if c.get("_program") != "ABA" or c["nomination_form"] not in PILOT_FORMS:
            continue
        form = PILOT_FORMS[c["nomination_form"]]
        g = groups.get(c["category_group"], "")
        code = c["code"]
        name = c["name"].replace("\ufffd", "-")
        industry = industry_of(code, name)
        sg = site_group_for(g, intros)
        if not sg:
            raise SystemExit(f"no website group for catalog group {g!r} ({code})")
        pilot.append({
            "code": code, "name": name, "group": g, "site_group": sg, "form_id": c["nomination_form"],
            "form": form, "live_category_id": c["id"],
            "description": descs.get(code) or descs.get(base_code(code)) or "",
            "fee_tier": fee_tier(code, name),
            "tags": {"nominee_types": nominee_types(code, name, g, form), "industry": industry,
                     "size_band": size_band(code, name), "revenue_band_usd": revenue_band(code, name),
                     "sector": sector_of(name, industry), "requires": attributes_required(code, name)},
        })

    # description_fallback: sibling (same base code) -> family heading paragraph -> group intro first paragraph
    by_base = {}
    for p in pilot:
        by_base.setdefault(base_code(p["code"]), []).append(p)
    for p in pilot:
        fb = ""
        if not is_substantive(p["description"]):
            sib = next((s["description"] for s in by_base[base_code(p["code"])]
                        if s is not p and is_substantive(s["description"])), "")
            fb = sib or family_base_text(p["code"], intros_md[p["site_group"]]) or first_paragraph(intros[p["site_group"]])
        p["description_fallback"] = fb

    pilot.sort(key=lambda x: (x["form_id"], x["code"]))
    by = {}
    for p in pilot:
        by[p["form"]] = by.get(p["form"], 0) + 1
    if by != EXPECTED_COUNTS:
        raise SystemExit(f"pilot category counts changed: {by} (expected {EXPECTED_COUNTS})")

    b_industries = {p["tags"]["industry"] for p in pilot if p["code"][0] == "B" and p["tags"]["industry"]}
    stray = sorted({p["tags"]["industry"] for p in pilot if p["tags"]["industry"]} - b_industries)
    if stray:
        print("WARNING industries outside the Company of the Year list:", stray)

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "forms").mkdir(exist_ok=True)
    json.dump(pilot, open(OUT / "categories.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(intros, open(OUT / "group_intros.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for fid in PILOT_FORMS:
        f = forms[fid]
        keep = {k: f[k] for k in ("id", "name", "dynamic_fields", "field_groups", "updated_at", "edition",
                                  "condition_authoring_enabled")}
        json.dump(keep, open(OUT / "forms" / f"{fid}.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump({"periods": FEE_PERIODS, "tiers": TIERS, "currency": "USD",
               "rule": "period = first one whose 'before' date (exclusive) is after the submission date, else the last",
               "note": "Transcribed from ABA27EntryFees.pdf. Fee PDF second step is 'before December 18'; the FAQ "
                       "lists the second early-bird deadline as January 11, 2027. Confirm with Stevie."},
              open(OUT / "fees.json", "w", encoding="utf-8"), indent=1)
    industries = sorted({p["tags"]["industry"] for p in pilot if p["tags"]["industry"]})
    families = {fam: {"label": FAMILY_BASES[fam], "codes": f"{fam}01-{fam}{last:02d}",
                      "industries": sorted({p["tags"]["industry"] for p in pilot
                                            if p["code"][0] == fam and p["tags"]["industry"]})}
                for fam, last in INDUSTRY_FAMILIES.items()}
    meta = {
        "snapshot_date": SNAPSHOT_DATE, "program": PROGRAM, "pilot_forms": PILOT_FORMS,
        "category_count": len(pilot), "category_counts": by,
        "industries": industries, "industry_aliases": INDUSTRY_ALIASES, "industry_families": families,
        "sectors": SECTORS, "tech_segments": TECH_SEGMENTS,
        "nominee_types": ["organization", "individual", "team", "product"],
        "company_size_bands": COMPANY_SIZE_BANDS,
        "sources": {"catalog": "live Stevie catalog copy 2026-11-24 (read-only)",
                    "website": f"{SITE_REPO}@{SITE_BRANCH}", "fees": "ABA27EntryFees.pdf"},
        "decisions": [
            "2026-11-26 (lead): Stevie drafts carry no shipping address (the entrant PATCH cannot store one). The "
            "adapter never sends one; verify_draft checks exists_in_category, status_saved, answers_equal, "
            "entry_details_present (the 8 fields Stevie needs for 'saved') and attachments_present.",
            "2026-11-26 (lead): an industry category is matched within its family's own list (B01-B46, A01-A36, "
            "D01-D35). An industry the family offers but that differs is not eligible; an industry the family "
            "does not offer is a needs-check item (the closest offered industry must be chosen).",
            "2026-11-26 (lead): Company of the Year bands follow the ABA website (employees and revenue); revenue "
            "unknown or outside the band is a needs-check item.",
        ],
        "assumptions_to_confirm": [
            "Company of the Year bands (B01-B46) follow the ABA website: Small <= 50 employees and revenue <= $10M; "
            "Medium-size <= 250 employees and revenue <= $50M; Large > 250 employees and revenue > $50M. Employees "
            "pick the band; revenue outside the band (or unknown) is a needs-check item, because the published "
            "bands leave gaps (e.g. 300 employees with $20M revenue fits none).",
            "Startup categories (B56, B58: 'began operations since January 1, 2024'; Q09: no rule published) are "
            "never filtered automatically; always a needs-check item.",
            "Second early-bird date: FAQ January 11, 2027 vs fee PDF December 18 step (fees use the PDF).",
            "Fee code mismatch for Technology Executive / Technical Professional (matched by name: N02 $255 tier, "
            "N01 free).",
            "Industry aliases: 'Education & Training' (A17) = 'Education & EdTech'; 'Non-Profit Organizations' "
            "(D29) = 'Non-Profit or Government Organizations'.",
            "Nominee types from website text: B48/B51/B54 accept an organization, team or individual; U16 "
            "recognizes organizations.",
            "L1 organization_size values: the backend accepts any text (max 51). The adapter maps employees to "
            "buckets 1-10, 11-49, 50-99, 100-249, 250-499, 500-999, 1000-4999, 5000+ (frontend examples: "
            "1-10, 11-49, 5000+). Confirm the entrant frontend's exact list.",
        ],
    }
    json.dump(meta, open(OUT / "meta.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    missing = [p["code"] for p in pilot if not is_substantive(p["description"])]
    print("pilot categories:", len(pilot), by, "| industries:", len(industries),
          "| without own description:", len(missing), "| without any text:",
          sum(1 for p in pilot if not is_substantive(p["description"]) and not p["description_fallback"]))
    spot = {"B34b", "B47b", "A09a", "D20", "D36", "D39", "J07", "P58", "W03a", "W03e", "N01", "N02"}
    for p in sorted((p for p in pilot if p["code"] in spot), key=lambda x: x["code"]):
        t = p["tags"]
        print(f"  {p['code']:5} {p['fee_tier']:5} {t['nominee_types']} ind={t['industry']} size={t['size_band']} "
              f"rev={t['revenue_band_usd']} sector={t['sector']} req={t['requires']} | {p['name']}")


if __name__ == "__main__":
    main()
