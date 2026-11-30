"""One log line per model call and per Stevie call, plus each MVP's milestones. Shared by both MVPs.

Fields: ts, mvp, run_id, step, kind, plus call-specific fields (tokens, latency, cost, errors).
Never logs secrets or the API key. Prompt and output text are logged only when NM_LOG_TEXT=1, so blind-review
exports can be built from them.

Storage: always a local JSON-lines copy (LOG_DIR/<kind>.jsonl). When DATABASE_URL is set (and NM_LOG_DB is not
"0"), the kinds llm_calls / stevie_calls / events are also inserted into MySQL (nm_llm_calls, nm_stevie_calls,
nm_events). A database failure never breaks the caller: the JSONL line then carries "db_error", and the database
is retried after NM_LOG_DB_RETRY_S seconds (default 60). read() and run_cost() prefer MySQL when it answers.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()
_db_lock = threading.Lock()
_engine_override = None
_db_state = {"ready": set(), "down_until": {}}
TS_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


class _DatabaseDown(Exception):
    """The database failed recently; skip it until the retry time."""


def _path(kind):
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    return config.LOG_DIR / f"{kind}.jsonl"


# ---------- MySQL sink ----------
def use_engine(engine):
    """Send DB log rows to this engine instead of DATABASE_URL's (tests); None restores the default."""
    global _engine_override
    _engine_override = engine
    reset_db_state()


def reset_db_state():
    with _db_lock:
        _db_state["ready"].clear()
        _db_state["down_until"].clear()


def _log_engine():
    if os.environ.get("NM_LOG_DB", "1") == "0":
        return None
    if _engine_override is not None:
        return _engine_override
    from . import db
    return db.engine() if db.configured() else None


def _usable(engine):
    """Engine ready for use (log tables ensured), or raise. Skips quickly while the database is marked down."""
    key = id(engine)
    with _db_lock:
        if _db_state["down_until"].get(key, 0) > time.time():
            raise _DatabaseDown("database marked unavailable; retrying later")
        ready = key in _db_state["ready"]
    if not ready:
        from . import db
        db.ensure_log_tables(engine)
        with _db_lock:
            _db_state["ready"].add(key)
    return engine


def _mark_down(engine):
    with _db_lock:
        _db_state["down_until"][id(engine)] = time.time() + float(os.environ.get("NM_LOG_DB_RETRY_S", "60"))
        _db_state["ready"].discard(id(engine))


def _fit(column, value):
    """(value for the column, keep the original in extra?) under STRICT sql_mode."""
    from sqlalchemy import Boolean, Integer, Numeric, String, Text
    if value is None:
        return None, False
    t = column.type
    try:
        if isinstance(t, Boolean):
            return bool(value), False
        if isinstance(t, Integer):
            return int(value), False
        if isinstance(t, Numeric):
            return float(value), False
        if isinstance(t, (String, Text)):
            s = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
            limit = t.length or 65535
            return s[:limit], len(s) > limit
    except (TypeError, ValueError):
        return None, True
    return value, False


def _db_row(table, kind, rec, epoch):
    row = {"ts": datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)}
    extra = {}
    for k, v in rec.items():
        if k in ("ts", "kind", "id", "extra"):
            continue
        if k in table.c:
            row[k], keep = _fit(table.c[k], v)
            if keep:
                extra[k] = v
        else:
            extra[k] = v
    row["extra"] = json.loads(json.dumps(extra, ensure_ascii=False, default=str)) if extra else None
    return row


def _db_insert(kind, rec, epoch):
    """Insert into MySQL; returns None on success or when disabled, else a short note. Never raises."""
    from . import db
    table = db.LOG_TABLES.get(kind)
    if table is None:
        return None
    try:
        engine = _log_engine()
    except Exception as e:
        return f"{e.__class__.__name__}"
    if engine is None:
        return None
    try:
        _usable(engine)
        with engine.begin() as conn:
            conn.execute(table.insert(), _db_row(table, kind, rec, epoch))
        return None
    except _DatabaseDown:
        return "skipped: database unavailable"
    except Exception as e:
        _mark_down(engine)
        return f"{e.__class__.__name__}"


def _db_read(kind, run_id):
    """Rows from MySQL in the JSONL shape, or None when the database is off; raises on database errors."""
    from sqlalchemy import select

    from . import db
    table = db.LOG_TABLES.get(kind)
    engine = _log_engine() if table is not None else None
    if engine is None:
        return None
    try:
        _usable(engine)
        q = select(table).order_by(table.c.id)
        if run_id is not None:
            q = q.where(table.c.run_id == run_id)
        with engine.connect() as conn:
            rows = conn.execute(q).mappings().all()
    except Exception:
        _mark_down(engine)
        raise
    out = []
    for r in rows:
        rec = {"ts": r["ts"].strftime("%Y-%m-%dT%H:%M:%S") + "+0000", "mvp": r["mvp"], "run_id": r["run_id"],
               "step": r["step"], "kind": kind}
        for k, v in r.items():
            if k not in ("id", "ts", "mvp", "run_id", "step", "extra") and v is not None:
                rec[k] = v
        rec.update(r["extra"] or {})
        out.append(rec)
    return out


# ---------- public API ----------
def log(kind, run_id=None, step=None, **fields):
    epoch = time.time()
    rec = {"ts": time.strftime(TS_FORMAT, time.localtime(epoch)), "mvp": config.MVP, "run_id": run_id,
           "step": step, "kind": kind, **fields}
    note = _db_insert(kind, rec, epoch)
    line = json.dumps(dict(rec, db_error=note) if note else rec, ensure_ascii=False, default=str)
    with _lock, open(_path(kind), "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return rec


def log_text_enabled():
    return os.environ.get("NM_LOG_TEXT", "0") == "1"


def _ts_key(rec):
    try:
        return datetime.strptime(rec.get("ts") or "", TS_FORMAT).timestamp()
    except ValueError:
        return 0.0


def _jsonl_read(kind, run_id=None):
    p = _path(kind)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if run_id is None or r.get("run_id") == run_id:
            out.append(r)
    return out


def read(kind, run_id=None):
    """Log rows of one kind (optionally one run). MySQL when it answers (plus local rows it never received),
    else the local JSONL copy."""
    try:
        rows = _db_read(kind, run_id)
    except Exception:
        rows = None
    if rows is None:
        return _jsonl_read(kind, run_id)
    missed = [r for r in _jsonl_read(kind, run_id) if r.get("db_error")]
    return sorted(rows + missed, key=_ts_key) if missed else rows


def run_cost(run_id):
    """Total model cost (USD) and tokens for one run."""
    calls = read("llm_calls", run_id)
    return {
        "calls": len(calls),
        "tokens_in": sum(c.get("tokens_in") or 0 for c in calls),
        "tokens_out": sum(c.get("tokens_out") or 0 for c in calls),
        "tokens_thinking": sum(c.get("tokens_thinking") or 0 for c in calls),
        "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 6),
        "latency_ms": [c.get("latency_ms") for c in calls],
    }


def export_run(run_id, dest):
    """Write every log line of a run to one file (for the evaluation coordinator)."""
    from pathlib import Path
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for kind in ("llm_calls", "stevie_calls", "events"):
        rows += read(kind, run_id)
    rows.sort(key=_ts_key)
    dest.write_text("\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows), encoding="utf-8")
    return len(rows)
