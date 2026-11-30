"""Checks before approval, mostly plain code: limits, required fields, placeholders, the eligibility window,
attachments, and traceability (every number and proper noun in a draft must appear in the user's own
answers). Messages are plain pass/fix sentences; never scores.

Levels: "pass" (fine), "fix" (blocks approval until fixed), "warn" (shown; the user decides).
"""
import re

from . import ai, fieldmap, textutil

PLACEHOLDER_RE = re.compile(
    r"\[[^\]]{0,60}\]|\{\{?[^}]{0,60}\}?\}|<[^>]{1,40}>|\bTBD\b|\bTBC\b|\bX{2,}\b|lorem ipsum|\?\?\?|"
    r"\binsert (?:here|name|number|date)\b|\[\s*\]", re.I)

# Achievements by nature: from before 2025 they never belong in an achievement box, labelled or not.
_STRONG = re.compile(r"\b(won|wins?|awards?|awarded|honou?red|recogni[sz]ed|raised|funding|seed|round|acquired|"
                     r"acquisitions?|milestones?|records?|ranked|named)\b", re.I)
_ACHIEVE_VERBS = re.compile(r"\b(launched|achieved|opened|grew|expanded|introduced|released|completed|signed|"
                            r"doubled|tripled|became)\b", re.I)
_HISTORY_CUES = re.compile(r"\b(founded|began|started|history|background|previously|earlier|originally|"
                           r"was established|until|before 2025|prior to 2025)\b", re.I)
STRICT_WINDOW = ("fbbdf6e72d032", "fb7a5515c86e5")   # organization achievements box, accomplishment bullets


def corpus_from(facts_texts, entry=None, extra=()):
    """Everything the user said (answers, entry details, their own review edits)."""
    parts = [t for t in facts_texts if t]
    if entry:
        parts += [str(v) for k, v in entry.items() if isinstance(v, (str, int, float)) and v]
    parts += [t for t in extra if t]
    return "\n".join(parts)


def untraceable(text, corpus, allow=()):
    """Numbers and proper nouns in text that are not in the corpus. Numbers are compared as whole values
    ("20" is not traced by "2025", "$182M" equals "182 million"); names as whole words."""
    src = corpus + "\n" + "\n".join(allow)
    low = textutil.norm_corpus(src)
    vals = textutil.number_values(src)
    missing = []
    for raw, v in textutil.numbers(text):
        if v not in vals:
            missing.append(raw)
    for w in textutil.proper_nouns(text):
        if not textutil.word_in(w, low):
            missing.append(w)
    seen, out = set(), []
    for m in missing:
        if m.lower() not in seen:
            seen.add(m.lower())
            out.append(m)
    return out


def _units(uid, text):
    """(paragraph is labelled background, sentence or bullet line) pairs."""
    if uid == fieldmap.BULLETS_UID:
        return [(False, ln.strip()) for ln in (text or "").splitlines() if ln.strip()]
    out = []
    for para in re.split(r"\n\s*\n", text or ""):
        labelled = para.strip().lower().startswith(("background", "before 2025"))
        out += [(labelled, s) for s in textutil.sentences(para)]
    return out


def window_issues(uid, text, start_year=2025):
    """Sentences in achievement boxes that use pre-2025 facts. Each: {year, sentence, level}.
    fix: presented as an achievement (blocks approval); plain or labelled history is allowed."""
    if uid not in fieldmap.ACHIEVEMENT_FIELDS:
        return []
    out = []
    for labelled, s in _units(uid, text):
        ys = textutil.years(s)
        if not ys or any(y >= start_year for y in ys):
            continue
        strong, verb = bool(_STRONG.search(s)), bool(_ACHIEVE_VERBS.search(s))
        if textutil.has_comparison(s) and not strong and not verb:
            continue  # an old year as the baseline of a comparison ("up from 92% in 2024") is fine
        if strong or uid in STRICT_WINDOW:
            level = "fix"
        elif labelled:
            continue  # history in a paragraph labelled "Background:"
        elif verb:
            level = "fix"
        elif uid == fieldmap.ESSAY_UID:
            level = "warn"  # plain history in the essay should sit in the labelled background paragraph
        else:
            continue
        out.append({"year": min(ys), "sentence": s, "level": level})
    return out


def label_history(text):
    """Essay: gather plain pre-2025 history into one opening paragraph labelled "Background:"."""
    bg, rest = [], []
    for para in re.split(r"\n\s*\n", text or ""):
        if para.strip().lower().startswith(("background", "before 2025")):
            bg.append(re.sub(r"^\s*(background|before 2025)\s*:?\s*", "", para.strip(), flags=re.I))
            continue
        keep = []
        for sent in textutil.sentences(para):
            ys = textutil.years(sent)
            if ys and all(y < 2025 for y in ys) and not textutil.has_comparison(sent):
                bg.append(sent)
            else:
                keep.append(sent)
        if keep:
            rest.append(" ".join(keep))
    if not bg:
        return text
    return "\n\n".join(["Background: " + " ".join(bg)] + rest)


def window_clean(uid, text):
    """Remove the sentences (or bullet lines) that present pre-2025 facts as achievements."""
    bad = {i["sentence"] for i in window_issues(uid, text) if i["level"] == "fix"}
    if not bad:
        return text
    if uid == fieldmap.BULLETS_UID:
        return "\n".join(ln for ln in (text or "").splitlines() if ln.strip() not in bad)
    paras = []
    for para in re.split(r"\n\s*\n", text or ""):
        kept = [s for s in textutil.sentences(para) if s not in bad]
        if kept:
            paras.append(" ".join(kept))
    return "\n\n".join(paras)


def check_field(field, text, corpus, *, attachments=0, allow=(), soft=()):
    """Checks for one field. field: dict from fieldmap.answer_fields (+ status).
    soft: untraceable items the user typed into this box themselves (a warning, not a blocker)."""
    text = text or ""
    n = len(text)
    lim = field.get("limit") or 0
    res = []
    if not text.strip():
        if field.get("required"):
            res.append({"kind": "required", "level": "fix", "msg": "This answer is required. Add it here, or "
                        "answer the question in the chat and I'll fill it."})
        return res
    if lim and n > lim:
        res.append({"kind": "limit", "level": "fix", "msg": f"Too long: {n:,} of {lim:,} characters. Shorten it "
                    f"by {n - lim:,}."})
    elif lim:
        res.append({"kind": "limit", "level": "pass", "msg": f"Fits the limit ({n:,} of {lim:,} characters)."})
    if PLACEHOLDER_RE.search(text):
        m = PLACEHOLDER_RE.search(text).group(0)
        res.append({"kind": "placeholder", "level": "fix", "msg": f"Replace the placeholder “{m}” with real "
                    f"text or remove it."})
    if field.get("uid") in fieldmap.DATE_FIELDS:
        d = textutil.latest_date(text)
        prob = textutil.date_problem(d) if d else "missing"
        if prob == "missing":
            res.append({"kind": "window", "level": "fix", "msg": "Add the release or update date."})
        elif prob == "before":
            res.append({"kind": "window", "level": "fix", "msg": "This date is before January 1, 2025. Product "
                        "categories need a release or an update since then."})
        elif prob == "after":
            res.append({"kind": "window", "level": "fix", "msg": "This date is after March 11, 2027, the end of the "
                        "eligibility period. Check the date."})
        else:
            res.append({"kind": "window", "level": "pass", "msg": "The date is inside the eligibility period."})
    else:
        issues = window_issues(field.get("uid"), text)
        hits = [i for i in issues if i["level"] == "fix"]
        soft_hits = [i for i in issues if i["level"] == "warn"]
        if soft_hits:
            res.append({"kind": "window", "level": "warn", "sentences": [i["sentence"] for i in soft_hits][:3],
                        "msg": "Facts from before 2025 should sit in a short opening paragraph that starts "
                               "\u201cBackground:\u201d, so judges don't read them as achievements."})
        if hits:
            yrs = ", ".join(str(y) for y in sorted({i["year"] for i in hits}))
            res.append({"kind": "window", "level": "fix", "sentences": [i["sentence"] for i in hits][:3],
                        "msg": f"Mentions {yrs} as an achievement: only achievements since January 1, 2025 count "
                               f"here. Remove it, or keep it as brief background in a paragraph that starts "
                               f"\u201cBackground:\u201d (awards, funding and other milestones from before 2025 "
                               f"belong in the history box only)."})
    missing = untraceable(text, corpus, allow)
    soft_l = {x.lower() for x in soft}
    hard = [m for m in missing if m.lower() not in soft_l]
    typed = [m for m in missing if m.lower() in soft_l]
    if hard:
        shown = ", ".join(f"\u201c{m}\u201d" for m in hard[:6])
        res.append({"kind": "trace", "level": "fix", "items": hard,
                    "msg": f"{shown} {'is' if len(hard) == 1 else 'are'} not in your answers. Check and "
                           f"remove {'it' if len(hard) == 1 else 'them'}, or type the correct fact yourself."})
    if typed:
        shown = ", ".join(f"\u201c{m}\u201d" for m in typed[:6])
        one = len(typed) == 1
        res.append({"kind": "trace", "level": "warn", "items": typed,
                    "msg": f"You typed {shown} here; {'it is' if one else 'they are'} not in your saved answers "
                           f"yet. Make sure {'it is' if one else 'they are'} right."})
    if not missing:
        res.append({"kind": "trace", "level": "pass", "msg": "Every number and name comes from your answers."})
    if field.get("sources") and "J2" in field["sources"] and text.strip() and not attachments:
        res.append({"kind": "attachments", "level": "warn", "msg": "This note mentions supporting material, but "
                    "no files or links are attached yet. Add them under Evidence, or remove the note."})
    return res


def blockers(checks):
    return [c for c in checks if c["level"] == "fix"]


# ---- AI second opinion on traceability -----------------------------------------------------------
TRACE_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "object", "properties": {
        "item": {"type": "string"}, "supported": {"type": "boolean"}, "source_quote": {"type": "string"}},
        "required": ["item", "supported", "source_quote"]}}},
    "required": ["items"],
}
SYS_TRACE = ("You check a Stevie nomination draft for invented facts. For each flagged item, say whether the "
             "user's answers support it (same fact in other words, an abbreviation, or simple arithmetic on "
             "their numbers). source_quote must be copied exactly from the answers; leave it empty if "
             "unsupported. Be strict.")


def ai_clear(run_id, items, draft_text, corpus):
    """Ask the model which flagged items are actually supported; accept only quotes found in the corpus."""
    if not items:
        return []
    prompt = (f"User's answers:\n{corpus[:12000]}\n\nDraft:\n{draft_text[:6000]}\n\nFlagged items: "
              + "; ".join(items) + "\nReply as JSON.")
    d = ai.data(run_id, "checker.trace", prompt, TRACE_SCHEMA, system=SYS_TRACE)
    if not d:
        return []
    low = textutil.norm_corpus(corpus)
    cleared = []
    for it in d.get("items", []):
        q = textutil.norm_corpus(it.get("source_quote") or "").strip()
        if it.get("supported") and len(q) >= 4 and q in low and it.get("item") in items:
            cleared.append(it["item"])
    return cleared
