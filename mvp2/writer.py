"""Writer: fills every answer field of a picked category's form from the user's saved answers.

- Separate boxes: the mapped answer rewritten to the box limit, for this category, without new facts.
- Essay box (form 273): one essay composed mainly from D1, enriched with C1/E1/D2 facts when given.
- Code enforces the limit (retry shorter, then trim at a sentence end) and removes untraceable items with
  one retry; anything still untraceable is flagged by the checker for the user.
- Facts dated before 2025 are history only. Missing answers leave the box empty and flagged.
Without the model, the user's own words are used (cleaned, window-filtered, trimmed).
"""
import re
from concurrent.futures import ThreadPoolExecutor

from foundation import catalog

from . import ai, checker, fieldmap, questions, textutil

SYSTEM = (
    "You fill one box of a Stevie Awards nomination form (The 2027 American Business Awards) from the "
    "nominee's own saved answers. " + ai.NO_NEW_FACTS + " " + ai.STYLE + " The eligibility period starts "
    "January 1, 2025: in boxes about achievements include only achievements from 2025 or later; an earlier "
    "fact may appear only as the baseline of a comparison (for example 'up from 92.1% in 2024'), never as an "
    "achievement. Older history belongs only in the history box. Write in the third person about the "
    "nominee. Plain text only: no headings, no markdown, no brackets, no placeholders. Stay within the "
    "character limit and do not pad. If the answers do not contain what the box asks for, return an empty "
    "text and name the gap.")

ESSAY_SYSTEM = SYSTEM + (" For the essay: short paragraphs separated by a blank line. If you use any fact from "
                         "before 2025, put it in one short opening paragraph that starts with 'Background:' and "
                         "never present awards, funding or milestones from before 2025 at all. Then the main "
                         "achievements since January 1, 2025 with their numbers and dates, then why they matter "
                         "(only comparisons the user gave), then a short close. A few achievements told well beat "
                         "a long list.")

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"},
                                           "gaps": {"type": "array", "items": {"type": "string"}}},
          "required": ["text", "gaps"]}

ANGLE_WORD = {"organization": "organization", "individual": "person", "team": "team or department",
              "product": "product or service"}


NAME_KEY = {"team": "team_name", "product": "product_name", "individual": "person_name"}


def nominee_name(entry, angle):
    """The nominee's name for one entry: the primary nominee, or the team / product / person / organization
    named in the entry details when the category is for that kind of nominee."""
    e = entry or {}
    primary = e.get("primary_type")
    if angle and angle != primary:
        if angle == "organization" and e.get("organization_name"):
            return e["organization_name"]
        if e.get(NAME_KEY.get(angle, "")):
            return e[NAME_KEY[angle]]
    return e.get("name") or e.get("organization_name") or "the nominee"


def _clean(t):
    t = (t or "").replace("\r\n", "\n").strip()
    t = re.sub(r"^\s*#+\s*", "", t, flags=re.M)          # no markdown headings
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)                  # no bold
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _bullets(t, limit, max_items=10):
    lines = [re.sub(r"^\s*(?:[-*•–]|\d+[.)])\s*", "", ln).strip() for ln in (t or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) <= 1 and t and ";" in t:
        lines = [p.strip() for p in t.split(";") if p.strip()]
    lines = lines[:max_items]
    out = []
    for ln in lines:
        cand = "\n".join(out + ["• " + ln])
        if limit and len(cand) > limit:
            break
        out.append("• " + ln)
    return "\n".join(out)


def _window_filter(text, strict=True):
    """Drop sentences that present only pre-2025 facts (fallback writer only)."""
    keep = []
    for s in textutil.sentences(text):
        ys = textutil.years(s)
        if ys and all(y < 2025 for y in ys) and not textutil.has_comparison(s):
            continue
        keep.append(s)
    return " ".join(keep)


def _window_filter_lines(text):
    """Bullet-list version: drop lines that present only pre-2025 facts."""
    keep = []
    for ln in (text or "").splitlines():
        ys = textutil.years(ln)
        if ys and all(y < 2025 for y in ys) and not textutil.has_comparison(ln):
            continue
        keep.append(ln)
    return "\n".join(keep)


def _background(c1, max_chars=400):
    """History for the essay, clearly labelled, without pre-2025 awards, funding or milestones."""
    keep = [s for s in textutil.sentences(c1) if not checker._STRONG.search(s)]
    text = textutil.trim_to_limit(" ".join(keep), max_chars)
    return ("Background: " + text) if text else ""


def _context(cat, entry, angle):
    desc = (cat.description or getattr(cat, "description_fallback", "") or "").strip()
    if not desc:
        desc = (getattr(cat, "group_intro", "") or "").strip()[:500]
    who = nominee_name(entry, angle)
    org = entry.get("organization_name") or ""
    return (f"Category: {cat.code} {cat.name} (group: {cat.group})\n"
            f"What it honors: {desc[:700] or 'see the category name'}\n"
            f"Nominee for this entry: {who} (a {ANGLE_WORD.get(angle, 'nominee')})"
            + (f", of {org}" if org and org != who else "")
            + (f". {entry.get('organization_description')}" if entry.get("organization_description") else "") + "\n")


def _fit(run_id, step, prompt, system, limit, corpus, bullets=False):
    """Model call + code-enforced limit + one retry to drop untraceable items. None if model unavailable."""
    d = ai.data(run_id, step, prompt, SCHEMA, system=system)
    if d is None:
        return None
    text = _clean(d.get("text"))
    gaps = [g for g in (d.get("gaps") or []) if isinstance(g, str) and g.strip()]
    tries = 0
    while limit and len(text) > limit and tries < 2:
        tries += 1
        target = int(limit * (0.92 if tries == 1 else 0.8))
        d2 = ai.data(run_id, step + ".shorter",
                     prompt + f"\n\nYour previous text had {len(text):,} characters; the limit is {limit:,}. "
                     f"Rewrite it to at most {target:,} characters, keeping the most important facts.\n"
                     f"Previous text:\n{text}", SCHEMA, system=system)
        if d2 is None:
            break
        text = _clean(d2.get("text"))
    if text:
        bad = checker.untraceable(text, corpus)
        if bad:
            d3 = ai.data(run_id, step + ".fix",
                         prompt + "\n\nYour previous text contained items that are NOT in the user's answers: "
                         + "; ".join(bad[:12]) + ". Rewrite it without them, changing nothing else.\n"
                         f"Previous text:\n{text}", SCHEMA, system=system)
            if d3 is not None and _clean(d3.get("text")):
                fixed = _clean(d3.get("text"))
                if len(checker.untraceable(fixed, corpus)) < len(bad):
                    text = fixed
    if bullets:
        text = _bullets(text, limit)
    if limit and len(text) > limit:
        text = textutil.trim_to_limit(text, limit)
    return text, gaps


def _answers_block(answers, qids):
    return ai.facts_block({q: answers[q] for q in qids if answers.get(q)})


def write_field(run_id, field, cat, angle, answers, entry, corpus, files=()):
    """Returns (text, gaps, origin)."""
    uid, limit = field["uid"], field["limit"]
    srcs = field["sources"]
    primary = [q for q in srcs if answers.get(q)]
    is_essay = uid == fieldmap.ESSAY_UID
    if is_essay:
        primary = [q for q in ["D1"] if answers.get("D1")]
    if not primary:
        return "", [f"No answer yet for: {', '.join(meter_short(q) for q in srcs) or 'this question'}"], "empty"
    if is_essay:
        others = [q for q in fieldmap.ESSAY_ENRICH + ["G1", "G3", "G4", "J2"] if answers.get(q)]
        prompt = (_context(cat, entry, angle) + f"Form box: \"{field['label']}\"\nCharacter limit: {limit:,}. Use "
                  f"the room the facts justify (up to {limit:,}); never pad.\n\nThe user's answers (main source "
                  f"[D1]; use the others to add background, significance and results):\n"
                  + _answers_block(answers, primary + others) + "\n\nReply as JSON: text, gaps.")
        out = _fit(run_id, "writer.essay", prompt, ESSAY_SYSTEM, limit, corpus)
        if out is not None:
            return checker.label_history(checker.window_clean(uid, out[0])), out[1], "writer"
        parts = []
        if answers.get("C1"):
            parts.append(_background(answers["C1"]))
        parts.append(_window_filter(answers["D1"]))
        if answers.get("E1"):
            parts.append(_window_filter(answers["E1"]))
        text = textutil.trim_to_limit("\n\n".join(p for p in parts if p), limit)
        return checker.label_history(checker.window_clean(uid, text)), [], "fallback"

    bullets = uid == fieldmap.BULLETS_UID
    is_date = uid in fieldmap.DATE_FIELDS
    others = [q for q in ("D1", "C1", "E1", "G1", "G3", "G4") if q not in primary and answers.get(q)]
    if uid in fieldmap.HISTORY_FIELDS or is_date:
        others = []
    fmt = ""
    if bullets:
        fmt = "Format: up to 10 lines, each one accomplishment since January 2025, each line starting with '• '.\n"
    elif is_date:
        fmt = ("Format: only the release date(s) and whether it was a brand-new product or a new version, "
               "e.g. 'March 3, 2025 (new version 2.0)'.\n")
    elif "J2" in srcs:
        names = [f["name"] for f in files] if files else []
        if names:
            fmt = "Files and links the user attached: " + "; ".join(names) + "\n"
    prompt = (_context(cat, entry, angle) + f"Form box: \"{field['label']}\"\nCharacter limit: {limit:,}.\n{fmt}"
              f"\nAnswers for this box:\n{_answers_block(answers, primary)}\n"
              + (f"\nOther answers (use only facts that belong in this box):\n{_answers_block(answers, others)}\n"
                 if others else "") + "\nReply as JSON: text, gaps.")
    out = _fit(run_id, "writer.field", prompt, SYSTEM, limit, corpus, bullets=bullets)
    if out is not None:
        return checker.window_clean(uid, out[0]), out[1], "writer"
    raw = "\n\n".join(answers[q] for q in primary)
    if bullets:
        return checker.window_clean(uid, _bullets(_window_filter_lines(raw), limit)), [], "fallback"
    if uid in fieldmap.ACHIEVEMENT_FIELDS:
        raw = _window_filter(raw)
    return checker.window_clean(uid, textutil.trim_to_limit(raw, limit)), [], "fallback"


def meter_short(q):
    from .meter import SHORT
    return SHORT.get(q, q)


def fill_one(run_id, code, angle, answers, entry, corpus, files=()):
    cat = catalog.get(code)
    fields = fieldmap.answer_fields(cat.form_id)
    out = []
    for f in fields:
        item = dict(f)
        if not f["sources"]:
            item.update(text="", gaps=["This question is not in our map yet: please answer it here."],
                        origin="unmapped")
        else:
            text, gaps, origin = write_field(run_id, f, cat, angle, answers, entry, corpus, files)
            item.update(text=text, gaps=gaps, origin=origin)
        item["status"] = field_status(item)
        item["confirmed"] = False
        item["opened"] = False
        out.append(item)
    return out


def field_status(item):
    if (item.get("text") or "").strip():
        return "filled"
    return "needs_input" if item.get("required") else "optional_empty"


def fill_many(run_id, picks, answers, entry, corpus, files=(), workers=4):
    """picks: [(code, angle)] -> {code: fields}. Fields of different drafts are written in parallel."""
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(picks) or 1))) as ex:
        futs = {code: ex.submit(fill_one, run_id, code, angle, answers, entry, corpus, files)
                for code, angle in picks}
        return {code: f.result() for code, f in futs.items()}


def edit_with_instruction(run_id, field, text, instruction, corpus):
    """Chat edit ('make this shorter'): rewrite the current text, no new facts, within the limit."""
    limit = field.get("limit") or 0
    prompt = (f"Form box: \"{field.get('label')}\"\nCharacter limit: {limit:,}\nUser's request: {instruction}\n\n"
              f"Current text:\n{text}\n\nThe user's saved answers (the only allowed facts):\n{corpus[:12000]}\n\n"
              "Apply the request. Reply as JSON: text, gaps.")
    out = _fit(run_id, "writer.edit", prompt, SYSTEM, limit, corpus, bullets=field.get("uid") == fieldmap.BULLETS_UID)
    if out is None:
        if re.search(r"\bshort|trim|cut|concise|brief", instruction, re.I) and limit:
            return textutil.trim_to_limit(text, int(min(len(text), limit) * 0.8)), "fallback"
        return None, "unavailable"
    return out[0], "writer"
