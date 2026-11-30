"""Depth follow-ups. Code finds the gaps Stevie's winning-entry guide cares about (a number, a date inside
the eligibility period, a comparison, evidence); Gemini phrases one short follow-up or decides the answer
is already enough. At most two follow-ups per question (the conductor counts). Without the model, a plain
template question is used.
"""
from . import ai, questions

SYSTEM = (
    "You are a warm, efficient interviewer helping someone prepare a Stevie Awards nomination (The 2027 "
    "American Business Awards; only achievements since January 1, 2025 count). You see one question, the "
    "user's answer, and gaps that plain code detected. Decide whether ONE short follow-up (at most 25 words) "
    "would close the most important gap: a missing number, a date inside the eligibility period, a "
    "comparison (with others in the industry or the nominee's own past), evidence, or more detail. If the "
    "answer is already specific enough for judges, set ask=false. Never suggest numbers, names or facts; "
    "only ask. Plain, friendly words; no jargon; no praise filler.")

SCHEMA = {
    "type": "object",
    "properties": {
        "ask": {"type": "boolean"},
        "gap": {"type": "string", "enum": ["number", "date", "window", "comparison", "evidence", "detail", "none"]},
        "question": {"type": "string"},
    },
    "required": ["ask", "gap", "question"],
}

TEMPLATES = {
    "number": "Can you put a number on that? For example how much, how many, or by what percentage.",
    "date": "When did that happen? A month and year is enough, as long as it's since January 2025.",
    "window": "Those dates are before 2025. Which results happened since January 1, 2025? Earlier ones still "
              "help as background.",
    "comparison": "How does that compare, either with others in your industry or with your own results before?",
    "evidence": "Is there anything that backs this up, like a rating, a review, a survey or a customer quote?",
    "detail": "Could you tell me a bit more? Judges like specifics, and the longest box has room for them.",
}


def followup(run_id, qid, answer, gaps, nominee="the nominee"):
    """Return {"gap", "question", "source"} or None when no follow-up is needed."""
    if not gaps:
        return None
    prompt = (f"Nominee: {nominee}\nQuestion [{qid}]: {questions.prompt_for(qid, nominee)}\n"
              f"User's answer so far:\n{answer.strip()}\n\nGaps detected by code (most important first): "
              f"{', '.join(gaps)}\nReply as JSON.")
    d = ai.data(run_id, "interviewer.followup", prompt, SCHEMA, system=SYSTEM)
    if d is None:
        return {"gap": gaps[0], "question": TEMPLATES[gaps[0]], "source": "template"}
    if not d.get("ask"):
        return None
    gap = d.get("gap") if d.get("gap") in gaps else gaps[0]
    q = (d.get("question") or "").strip() or TEMPLATES[gap]
    return {"gap": gap, "question": q[:300], "source": "model"}
