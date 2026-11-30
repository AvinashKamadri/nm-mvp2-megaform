"""The only place MVP 2 talks to the model: every call goes through `foundation.gateway`.

Each call has a clear step name (interviewer.followup, helper.explain, matcher.fit, writer.field, ...).
If the model is unavailable (bad key, network, spend cap), `call` returns None and the caller uses its
plain-code fallback, so the product keeps working; the failure is already in the gateway log and we add
an `ai_unavailable` event for the run.
"""
import threading
import time

from foundation import gateway, logs

_status_lock = threading.Lock()
STATUS = {}  # run_id -> {"ok": n, "fail": n, "streak": consecutive failures, "last_fail": ts, "last_error": str}
BREAKER_STREAK = 3      # after this many failures in a row...
BREAKER_PAUSE_S = 60    # ...skip the model for this long (fast plain-code fallbacks instead of slow errors)


def _note(run_id, ok, err=None):
    with _status_lock:
        s = STATUS.setdefault(run_id, {"ok": 0, "fail": 0, "streak": 0, "last_fail": 0.0, "last_error": None})
        if ok:
            s["ok"] += 1
            s["streak"] = 0
        else:
            s["fail"] += 1
            s["streak"] += 1
            s["last_fail"] = time.time()
            s["last_error"] = err


def _breaker_open(run_id):
    s = STATUS.get(run_id)
    return bool(s) and s["streak"] >= BREAKER_STREAK and time.time() - s["last_fail"] < BREAKER_PAUSE_S


def status(run_id):
    """'live' (last calls worked), 'offline' (calls failing: plain-code fallbacks in use) or 'idle'."""
    s = STATUS.get(run_id)
    if not s or not (s["ok"] or s["fail"]):
        return "idle"
    return "offline" if s["streak"] else "live"


STYLE =("Stevie Awards style: modest, specific, plain English; a few accomplishments told well; "
         "evidence named where the user named it.")
NO_NEW_FACTS = ("Use only facts the user gave. Never add numbers, names, dates, awards, customers, "
                "comparisons or claims that are not in the user's own answers.")


# Finish reasons that mean the reply is complete. Anything else (MAX_TOKENS, SAFETY, ...) is a failure:
# a truncated reply is never used as an answer.
OK_FINISH = {"", "STOP", "FINISH_REASON_UNSPECIFIED"}


def call(run_id, step, prompt, system=None, schema=None, temperature=None, history=None):
    """One model call with the shared output-token cap (the gateway default, identical for every step and both
    MVPs). Returns gateway.Result, or None when the model is unavailable or the reply is truncated."""
    messages = list(history or []) + [{"role": "user", "text": prompt}]
    if _breaker_open(run_id):
        return None
    try:
        res = gateway.Gateway(run_id).generate(step=step, messages=messages, system=system, schema=schema,
                                               temperature=temperature)
    except Exception as e:  # GatewayError, SpendCapReached, network: fall back to code
        logs.log("events", run_id, "ai_unavailable", for_step=step, error=e.__class__.__name__)
        _note(run_id, False, e.__class__.__name__)
        return None
    finish = str(res.finish_reason or "").upper()
    if finish not in OK_FINISH:
        logs.log("events", run_id, "ai_incomplete", for_step=step, finish_reason=finish)
        _note(run_id, False, "finish_" + finish.lower())
        return None
    if schema is not None and not isinstance(res.data, (dict, list)):
        logs.log("events", run_id, "ai_bad_json", for_step=step)
        _note(run_id, False, "bad_json")
        return None
    _note(run_id, True)
    return res


def data(run_id, step, prompt, schema, system=None):
    """Structured call: returns the parsed JSON (dict) or None."""
    res = call(run_id, step, prompt, system=system, schema=schema)
    return res.data if res is not None else None


def text(run_id, step, prompt, system=None):
    res = call(run_id, step, prompt, system=system)
    if res is None or not (res.text or "").strip():
        return None
    return res.text.strip()


def facts_block(answers, labels=None):
    """Format the user's saved answers for a prompt: one block per question id."""
    from . import questions
    lines = []
    for qid, txt in answers.items():
        if not txt:
            continue
        label = (labels or {}).get(qid) or (questions.Q[qid].prompt if qid in questions.Q else qid)
        label = label.replace("{nominee}", "the nominee").replace("{org}", "the organization")
        lines.append(f"[{qid}] {label}\n{txt.strip()}")
    return "\n\n".join(lines)
