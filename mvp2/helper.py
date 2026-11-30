"""Help at any question: Explain, Give me an example, Help me answer.

Examples are always about a made-up nominee, clearly labelled, and never copied into answers.
Help me answer asks 2-3 small questions, then drafts an answer only from the user's replies; the user
edits or approves the draft before it is kept. Every step has a plain-code fallback.
"""
from . import ai, questions, textutil

EXAMPLE_LABEL = "Example for a made-up nominee. It is not added to your answers."

SYS_EXPLAIN = (
    "You explain one question of a Stevie Awards nomination interview in plain words (at most 3 short "
    "sentences, under 70 words): what the question is after and what judges look for. Follow Stevie's "
    "winning-entry advice: modest and specific, a few accomplishments told well, evidence for every claim, "
    "only achievements since January 1, 2025 count. Address the user as 'you'. No lists, no markdown.")

SYS_EXAMPLE = (
    "You write a short model answer (at most 450 characters) for a Stevie Awards nomination question, for a "
    "MADE-UP nominee in a different industry from the user's. Invent a clearly fictional nominee; never use "
    "the user's name, organization, numbers or facts. Modest, specific, with numbers and dates since "
    "January 2025. Plain text only.")

SYS_MICRO = (
    "You help someone answer one Stevie Awards nomination question by breaking it into 2 or 3 small, easy "
    "questions (each at most 15 words): numbers, dates since January 2025, a comparison, or evidence. Do not "
    "repeat what the user already said. Never suggest facts.")

SYS_DRAFT = (
    "You draft an answer to a Stevie Awards nomination question using ONLY the user's own replies below. "
    + ai.NO_NEW_FACTS + " " + ai.STYLE +
    " Write in the third person about the nominee, as plain text. If the replies contain nothing usable, "
    "return an empty string.")

MICRO_SCHEMA = {"type": "object", "properties": {"questions": {"type": "array", "items": {"type": "string"}}},
                "required": ["questions"]}
DRAFT_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}


def explain(run_id, qid, nominee="the nominee", answer_so_far=""):
    q = questions.Q[qid]
    base = q.explain
    if q.stage == 0 and qid not in ("opener",):
        return base  # setup questions: the fixed text is already exact
    prompt = (f"Question: {questions.prompt_for(qid, nominee)}\nNominee: {nominee}\n"
              f"Guidance to build on: {base}\n"
              + (f"What the user has said so far: {answer_so_far[:800]}\n" if answer_so_far else "")
              + "Explain it to the user.")
    t = ai.text(run_id, "helper.explain", prompt, system=SYS_EXPLAIN)
    return t or base


def example(run_id, qid, nominee_types=()):
    q = questions.Q[qid]
    prompt = (f"Question: {questions.prompt_for(qid, 'the nominee')}\nThe user's nominee is: "
              f"{', '.join(nominee_types) or 'an organization'}. Write the example for a different, made-up "
              f"nominee of the same kind.")
    t = ai.text(run_id, "helper.example", prompt, system=SYS_EXAMPLE)
    return (t or q.example or "").strip()


def micro_questions(run_id, qid, nominee="the nominee", answer_so_far=""):
    q = questions.Q[qid]
    prompt = (f"Question: {questions.prompt_for(qid, nominee)}\n"
              + (f"Already said: {answer_so_far[:1200]}\n" if answer_so_far else "")
              + "Give 2 or 3 small questions as JSON.")
    d = ai.data(run_id, "helper.help", prompt, MICRO_SCHEMA, system=SYS_MICRO)
    qs = [s.strip() for s in (d or {}).get("questions", []) if isinstance(s, str) and s.strip()]
    if len(qs) < 2:
        qs = list(q.micro) or ["What would you say, in a sentence or two?", "Any number or date that goes with it?"]
    return qs[:3]


def draft(run_id, qid, nominee, qas, answer_so_far=""):
    """qas: [(micro question, reply)]. Returns a draft built only from the replies (may be empty)."""
    useful = [(mq, r.strip()) for mq, r in qas if r and not textutil.is_dont_know(r)]
    if not useful and not answer_so_far:
        return ""
    replies = "\n".join(f"Q: {mq}\nA: {r}" for mq, r in useful)
    prompt = (f"Nominee: {nominee}\nInterview question: {questions.prompt_for(qid, nominee)}\n"
              + (f"What the user said earlier: {answer_so_far}\n" if answer_so_far else "")
              + f"The user's replies:\n{replies}\n\nDraft the answer (JSON).")
    d = ai.data(run_id, "helper.help_draft", prompt, DRAFT_SCHEMA, system=SYS_DRAFT)
    text = ((d or {}).get("text") or "").strip()
    if d is None or not text:
        parts = ([answer_so_far.strip()] if answer_so_far else []) + [r for _, r in useful]
        text = " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts)
    return text
