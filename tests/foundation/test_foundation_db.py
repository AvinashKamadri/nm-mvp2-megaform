"""MySQL tests. They use TEST_DATABASE_URL only (never DATABASE_URL) and skip themselves with a clear message
when it is unset or MySQL does not answer. Rows they write carry a unique run_id and are deleted afterwards;
the nm_* log tables are left in place (CREATE TABLE IF NOT EXISTS)."""
import json
import uuid

import pytest
from sqlalchemy import select, text

from foundation import config, db, logs

BROKEN_URL = "mysql+pymysql://nobody:nothing@127.0.0.1:1/none"  # nothing listens on port 1


@pytest.fixture(scope="module")
def test_engine():
    if not db.configured(test=True):
        pytest.skip("TEST_DATABASE_URL is not set: skipping the MySQL tests")
    if not db.available(test=True):
        pytest.skip("MySQL at TEST_DATABASE_URL is unreachable: skipping the MySQL tests")
    eng = db.engine(test=True)
    db.ensure_log_tables(eng)
    return eng


@pytest.fixture
def run_id(test_engine, monkeypatch):
    monkeypatch.setenv("NM_LOG_DB", "1")
    logs.use_engine(test_engine)
    rid = "nmtest-" + uuid.uuid4().hex[:16]
    yield rid
    logs.use_engine(None)
    with test_engine.begin() as conn:
        for t in db.LOG_TABLES.values():
            conn.execute(t.delete().where(t.c.run_id == rid))


@pytest.fixture
def broken_engine(monkeypatch):
    monkeypatch.setenv("DB_CONNECT_TIMEOUT", "1")
    eng = db.make_engine(BROKEN_URL)
    yield eng
    eng.dispose()


def jsonl(kind):
    p = config.LOG_DIR / f"{kind}.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


# ---------- no MySQL needed ----------
def test_url_normalisation_and_settings(monkeypatch):
    u = db._url("mysql://user:secret@127.0.0.1:3307/nm")
    assert u.drivername == "mysql+pymysql" and u.query["charset"] == "utf8mb4"
    with pytest.raises(ValueError):
        db._url("postgresql://user:secret@localhost/nm")
    args = db.connect_args()
    assert "STRICT_ALL_TABLES" in args["init_command"] and "ssl" not in args
    monkeypatch.setenv("DB_SSL_CA", "/certs/rds-global-bundle.pem")
    assert db.connect_args()["ssl"] == {"ca": "/certs/rds-global-bundle.pem"}


def test_not_configured(monkeypatch):
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    assert db.available(test=True) is False
    with pytest.raises(db.DatabaseNotConfigured):
        db.engine(test=True)


def test_log_tables_ddl_is_idempotent_text():
    ddl = db.log_table_ddl()
    assert set(ddl) == {"nm_llm_calls", "nm_stevie_calls", "nm_events"}
    for stmt in ddl.values():
        assert stmt.startswith("CREATE TABLE IF NOT EXISTS") and "ENGINE=InnoDB" in stmt and "utf8mb4" in stmt


def test_database_failure_never_breaks_the_caller(broken_engine, monkeypatch):
    monkeypatch.setenv("NM_LOG_DB", "1")
    logs.use_engine(broken_engine)
    rec = logs.log("events", "nmtest-broken", "first_unlock", categories=3)
    assert rec["categories"] == 3 and "db_error" not in rec
    logs.log("events", "nmtest-broken", "second")
    rows = jsonl("events")
    assert rows[0]["db_error"] and rows[1]["db_error"] == "skipped: database unavailable"
    assert [r["step"] for r in logs.read("events", "nmtest-broken")] == ["first_unlock", "second"]


# ---------- MySQL (TEST_DATABASE_URL) ----------
def test_engine_settings(test_engine):
    assert test_engine.dialect.name == "mysql" and test_engine.dialect.driver == "pymysql"
    assert db.engine(test=True) is test_engine
    assert getattr(test_engine.pool, "_pre_ping", True) is True
    assert getattr(test_engine.pool, "_recycle", db.POOL_RECYCLE_S) == db.POOL_RECYCLE_S
    with test_engine.connect() as conn:
        assert "STRICT_ALL_TABLES" in conn.execute(text("SELECT @@SESSION.sql_mode")).scalar()
        assert conn.execute(text("SELECT @@character_set_connection")).scalar() == "utf8mb4"
    assert db.available(test=True) is True


def test_log_tables_exist(test_engine):
    db.ensure_log_tables(test_engine)  # again: no error
    with test_engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT TABLE_NAME, ENGINE, TABLE_COLLATION FROM information_schema.TABLES "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME IN ('nm_llm_calls', 'nm_stevie_calls', 'nm_events')"
        )).all()
    assert {r[0] for r in rows} == {"nm_llm_calls", "nm_stevie_calls", "nm_events"}
    assert all(r[1] == "InnoDB" and r[2].startswith("utf8mb4") for r in rows)


def test_llm_call_rows_round_trip(test_engine, run_id):
    logs.log("llm_calls", run_id, "write", model="gemini-4-argon", ok=True, tokens_in=1000, tokens_out=200,
             tokens_thinking=300, cost_usd=0.0062, latency_ms=850, finish_reason="STOP",
             function_calls=["lookup"], thinking_level="medium")
    logs.log("llm_calls", run_id, "write:fake", model="gemini-4-argon", ok=True, fake=True, tokens_in=0,
             tokens_out=0, tokens_thinking=0, cost_usd=0.0, latency_ms=1)
    assert not any(r.get("db_error") for r in jsonl("llm_calls"))
    with test_engine.connect() as conn:
        row = conn.execute(select(db.LLM_CALLS).where(db.LLM_CALLS.c.run_id == run_id)
                           .order_by(db.LLM_CALLS.c.id)).mappings().first()
    assert row["tokens_in"] == 1000 and row["ok"] is True and row["cost_usd"] == 0.0062 and row["fake"] is None
    assert row["extra"] == {"function_calls": ["lookup"], "thinking_level": "medium"}
    got = logs.read("llm_calls", run_id)
    assert [r["step"] for r in got] == ["write", "write:fake"]
    first = got[0]
    assert first["kind"] == "llm_calls" and first["mvp"] == config.MVP and first["run_id"] == run_id
    assert first["function_calls"] == ["lookup"] and first["finish_reason"] == "STOP" and "fake" not in first
    assert got[1]["fake"] is True
    assert logs.run_cost(run_id) == {"calls": 2, "tokens_in": 1000, "tokens_out": 200, "tokens_thinking": 300,
                                     "cost_usd": 0.0062, "latency_ms": [850, 1]}


def test_stevie_calls_events_and_export(test_engine, run_id, tmp_path):
    logs.log("stevie_calls", run_id, "save_full_draft", method="PATCH", path="/nominations/12", status=200,
             latency_ms=40, ok=True)
    logs.log("stevie_calls", run_id, "reachable", method="GET", path="/livez", status=None, latency_ms=5, ok=False,
             error="ConnectionError")
    logs.log("events", run_id, "first_unlock", categories=184)
    calls = logs.read("stevie_calls", run_id)
    assert calls[0]["method"] == "PATCH" and calls[0]["status"] == 200 and calls[0]["ok"] is True
    assert "status" not in calls[1] and calls[1]["error"] == "ConnectionError"
    assert logs.read("events", run_id)[0]["categories"] == 184
    assert logs.export_run(run_id, tmp_path / "run.jsonl") == 3


def test_long_values_and_unicode_survive_strict_mode(test_engine, run_id):
    step, path = "s" * 300, "/x" * 400
    logs.log("stevie_calls", run_id, step, method="GET", path=path, status=200, latency_ms=1, ok=True,
             error="ünïcødé ✓ 😀")
    assert not jsonl("stevie_calls")[-1].get("db_error")
    with test_engine.connect() as conn:
        row = conn.execute(select(db.STEVIE_CALLS).where(db.STEVIE_CALLS.c.run_id == run_id)).mappings().first()
    assert len(row["step"]) == 191 and len(row["path"]) == 512
    got = logs.read("stevie_calls", run_id)[0]
    assert got["step"] == step and got["path"] == path and got["error"] == "ünïcødé ✓ 😀"


def test_read_includes_rows_the_database_missed(test_engine, run_id, broken_engine):
    logs.log("events", run_id, "one")
    logs.use_engine(broken_engine)
    logs.log("events", run_id, "two")
    logs.use_engine(test_engine)
    assert [r["step"] for r in logs.read("events", run_id)] == ["one", "two"]
