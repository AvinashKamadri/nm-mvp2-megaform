"""Plain-code text helpers: "I don't know" detection, depth gaps, dates, numbers, names, trimming."""
import re
from datetime import date

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
_MON_ABBR = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}
_MON_ABBR["sept"] = 9
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
                "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
                "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100, "dozen": 12, "half": 0.5,
                "double": 2, "doubled": 2, "twice": 2, "triple": 3, "tripled": 3}

_DONT_KNOW = re.compile(
    r"^\s*(i\s*(do\s*not|don'?t|dont)\s*know|not\s*sure|no\s*idea|unknown|n/?a|none|nothing|skip|pass|"
    r"i\s*(do\s*not|don'?t)\s*have\s*(that|this|it|any)?|no\s*data|not\s*applicable|prefer\s*not\s*to\s*say)"
    r"[\s.!,]*$", re.I)


def is_dont_know(text):
    return not (text or "").strip() or bool(_DONT_KNOW.match(text or ""))


def has_number(text):
    return bool(re.search(r"\d", text or ""))


def years(text):
    return [int(y) for y in re.findall(r"(?<![\d$.,])((?:19|20)\d\d)(?![\d%])", text or "")]


def has_month(text):
    t = (text or "").lower()
    return any(re.search(r"\b" + m + r"\b", t) for m in MONTHS) or bool(
        re.search(r"\b(jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b\.?", t))


def has_window_date(text, start_year=2025):
    return any(y >= start_year for y in years(text))


def only_old_years(text, start_year=2025):
    ys = years(text)
    return bool(ys) and all(y < start_year for y in ys)


_COMPARISON = re.compile(
    r"\b(than|compared|comparison|versus|vs\.?|benchmark|industry|average|peers?|competitors?|rivals?|"
    r"from\s+[\$\d].{0,40}?\bto\b|up\s+from|down\s+from|rose|fell|grew|growth|increased?|decreased?|"
    r"improved?|reduced?|cut|doubled|tripled|times|previous|prior|last\s+year|before)\b|%", re.I)

_EVIDENCE = re.compile(
    r"\b(report|survey|audit(ed)?|press|release|review(s|ed)?|rating|rated|testimonial|quote|award|"
    r"certif\w*|study|data|dashboard|article|letter|scorecard|export|summary|newsletter|link|url|"
    r"stars?|out\s+of\s+5|nps|g2|capterra|trustpilot|said|says)\b|https?://|\"", re.I)


def has_comparison(text):
    return bool(_COMPARISON.search(text or ""))


def has_evidence(text):
    return bool(_EVIDENCE.search(text or ""))


def gaps(text, checks, detail_min=0, start_year=2025):
    """Depth gaps a follow-up could close, in priority order."""
    out = []
    t = text or ""
    for c in checks:
        if c == "number" and not has_number(t):
            out.append("number")
        elif c == "date":
            if not years(t) and not has_month(t):
                out.append("date")
            elif only_old_years(t, start_year):
                out.append("window")
        elif c == "comparison" and not has_comparison(t):
            out.append("comparison")
        elif c == "evidence" and not has_evidence(t):
            out.append("evidence")
        elif c == "detail" and detail_min and len(t.strip()) < detail_min:
            out.append("detail")
    return out


# ---- dates ---------------------------------------------------------------------------------------
def find_dates(text):
    """Dates mentioned in text as (year, month or None, day or None)."""
    t = text or ""
    out = []
    for m in re.finditer(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t):
        out.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b", t):
        out.append((int(m.group(3)), int(m.group(1)), int(m.group(2))))
    for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:(\d{1,2})"
                         r"(?:st|nd|rd|th)?,?\s+)?((?:19|20)\d\d)\b", t, re.I):
        mon = _MON_ABBR.get(m.group(1).lower()[:4] if m.group(1).lower().startswith("sept") else m.group(1).lower()[:3])
        out.append((int(m.group(3)), mon, int(m.group(2)) if m.group(2) else None))
    if not out:
        for y in years(t):
            out.append((y, None, None))
    return out


def latest_date(text):
    ds = find_dates(text)
    if not ds:
        return None
    return max(ds, key=lambda d: (d[0], d[1] or 0, d[2] or 0))


def date_in_window(d, start=date(2025, 1, 1), end=date(2027, 3, 11)):
    y, m, dd = d
    lo = (y, m or 12, dd or 31)
    hi = (y, m or 1, dd or 1)
    return lo >= (start.year, start.month, start.day) and hi <= (end.year, end.month, end.day)


# ---- traceability: numbers and proper nouns ------------------------------------------------------
_NUM_RE = re.compile(r"(?<![\w.])\$?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|percent|k\b|m\b|bn\b|b\b|million|billion|thousand))?",
                     re.I)


def _num_value(tok):
    t = tok.lower().replace("$", "").replace(",", "").strip()
    mult = 1
    for suf, m in (("percent", 1), ("%", 1), ("million", 1e6), ("billion", 1e9), ("thousand", 1e3),
                   ("bn", 1e9), ("k", 1e3), ("m", 1e6), ("b", 1e9)):
        if t.endswith(suf):
            t = t[: -len(suf)].strip()
            mult = m
            break
    try:
        return round(float(t) * mult, 6)
    except ValueError:
        return None


def numbers(text):
    """Number tokens in text: [(raw, value)]."""
    out = []
    for m in _NUM_RE.finditer(text or ""):
        raw = m.group(0).strip()
        v = _num_value(raw)
        if v is not None:
            out.append((raw, v))
    return out


def number_values(text):
    vals = {v for _, v in numbers(text)}
    for w, n in NUMBER_WORDS.items():
        if re.search(r"\b" + w + r"\b", text or "", re.I):
            vals.add(float(n))
    return vals


_COMMON_CAPS = {
    "i", "a", "an", "the", "this", "that", "these", "those", "it", "its", "our", "we", "they", "their", "he",
    "she", "his", "her", "in", "on", "at", "by", "for", "from", "to", "of", "and", "or", "but", "with", "as",
    "since", "after", "before", "during", "over", "under", "between", "across", "through", "while", "when",
    "where", "which", "who", "what", "why", "how", "all", "each", "every", "both", "more", "most", "many",
    "first", "second", "third", "new", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "also", "today", "now", "then", "there", "here", "up", "down", "year", "years", "us", "usa", "u.s.",
    "ceo", "cfo", "coo", "cto", "vp", "ai", "ml", "b2b", "b2c", "saas", "kpi", "roi", "esg", "pdf", "png",
    "url", "faq", "stevie", "stevies", "american", "business", "awards", "award", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday", "q1", "q2", "q3", "q4", "version", "inc", "llc",
    "ltd", "co", "corp", "company", "team", "department", "organization", "product", "service", "judges",
    "customers", "customer", "employees", "together", "overall", "additionally", "moreover", "furthermore",
    "however", "finally", "notably", "importantly", "meanwhile", "beyond", "within", "despite", "because",
    "although", "these", "key", "results", "result", "growth", "revenue", "sales", "attachments", "attachment",
} | set(MONTHS)


def proper_nouns(text):
    """Capitalised words that are not at a sentence start and are not common words."""
    out = []
    t = text or ""
    for m in re.finditer(r"(?<![\w'])([A-Z][A-Za-z0-9&'\-]*[A-Za-z0-9]|[A-Z]{2,}[0-9]*)(?![\w'])", t):
        w = m.group(1)
        start = m.start()
        before = t[:start].rstrip()
        if not before or before[-1] in ".!?:;\n\"'(•-–—*" or before.endswith("“"):
            continue
        if w.lower().strip("'") in _COMMON_CAPS:
            continue
        out.append(w)
    return out


def norm_corpus(text):
    return re.sub(r"\s+", " ", (text or "").lower())


def word_in(word, corpus_lower):
    """Whole-word match of a name in the corpus, allowing only a plural or possessive ending."""
    w = word.lower().strip("'")
    base = re.sub(r"('s|s')$", "", w)
    variants = {w, base, base + "s", base + "'s"}
    if base.endswith("s") and len(base) > 3:
        variants.add(base[:-1])
    for v in variants:
        if v and re.search(r"(?<![a-z0-9])" + re.escape(v) + r"(?![a-z0-9])", corpus_lower):
            return True
    return False


def date_problem(d, start=date(2025, 1, 1), end=date(2027, 3, 11)):
    """None when the date is inside the eligibility period, else 'before' or 'after'."""
    y, m, dd = d
    if (y, m or 12, dd or 31) < (start.year, start.month, start.day):
        return "before"
    if (y, m or 1, dd or 1) > (end.year, end.month, end.day):
        return "after"
    return None


# ---- trimming ------------------------------------------------------------------------------------
def trim_to_limit(text, limit):
    """Cut at the last sentence (or line) end that fits. Never adds anything."""
    text = (text or "").strip()
    if not limit or len(text) <= limit:
        return text
    cut = text[:limit]
    best = -1
    for sep in ("\n", ". ", "! ", "? ", ".\"", ".)"):
        i = cut.rfind(sep)
        if i > best:
            best = i + (1 if sep != "\n" else 0)
    if best >= limit * 0.5:
        return cut[:best].rstrip()
    i = cut.rfind(" ")
    return (cut[:i] if i > 0 else cut).rstrip(" ,;:-")


def sentences(text):
    parts = re.split(r"(?<=[.!?])\s+|\n+", text or "")
    return [p.strip() for p in parts if p.strip()]


def fmt_int(n):
    return f"{n:,}"
