"""MySQL access for the shared foundation (org-wide decision: all stored data lives in MySQL). Identical in both repos.

  engine(test=False)         cached SQLAlchemy 2 engine from env DATABASE_URL (TEST_DATABASE_URL when test=True)
  available(test=False)      quick connect check; never raises
  ensure_log_tables(engine)  CREATE TABLE IF NOT EXISTS nm_llm_calls, nm_stevie_calls, nm_events (InnoDB, utf8mb4)

Engine settings: PyMySQL driver, utf8mb4, pool_pre_ping, pool_recycle 280 s, small pool, session sql_mode with
STRICT_ALL_TABLES, TLS when env DB_SSL_CA names a CA bundle (production RDS requires TLS).
The URLs come from the repo's git-ignored .env; they and their passwords are never printed or logged.
The foundation creates only its own nm_* log tables; each MVP owns its other tables.
"""
import os
import threading

from sqlalchemy import JSON, BigInteger, Boolean, Column, Integer, MetaData, Numeric, String, Table, Text, create_engine, text
from sqlalchemy.dialects.mysql import DATETIME
from sqlalchemy.engine import make_url

from . import config  # noqa: F401  (loads the repo's .env into the environment)

SQL_MODE = ("STRICT_ALL_TABLES,ONLY_FULL_GROUP_BY,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,"
            "NO_ENGINE_SUBSTITUTION")
POOL_RECYCLE_S = 280
_engines = {}
_lock = threading.Lock()


class DatabaseNotConfigured(RuntimeError):
    pass


def database_url(test=False) -> str:
    return os.environ.get("TEST_DATABASE_URL" if test else "DATABASE_URL", "").strip()


def configured(test=False) -> bool:
    return bool(database_url(test))


def _url(raw):
    u = make_url(raw)
    if u.get_backend_name() != "mysql":
        raise ValueError("the foundation stores data in MySQL only (expected a mysql+pymysql:// URL)")
    if u.get_driver_name() != "pymysql":
        u = u.set(drivername="mysql+pymysql")
    query = dict(u.query)
    query["charset"] = "utf8mb4"
    return u.set(query=query)


def connect_args():
    args = {"connect_timeout": int(os.environ.get("DB_CONNECT_TIMEOUT", "3")),
            "init_command": f"SET SESSION sql_mode='{SQL_MODE}'"}
    ca = os.environ.get("DB_SSL_CA", "").strip()
    if ca:
        args["ssl"] = {"ca": ca}  # verifies the server certificate and host name
    return args


def make_engine(raw_url):
    """A new engine with the foundation's settings (engine() caches one per URL)."""
    return create_engine(_url(raw_url), pool_pre_ping=True, pool_recycle=POOL_RECYCLE_S,
                         pool_size=int(os.environ.get("DB_POOL_SIZE", "3")),
                         max_overflow=int(os.environ.get("DB_MAX_OVERFLOW", "2")), pool_timeout=10,
                         connect_args=connect_args(), hide_parameters=True)


def engine(test=False):
    """Cached engine for DATABASE_URL (or TEST_DATABASE_URL when test=True)."""
    raw = database_url(test)
    if not raw:
        raise DatabaseNotConfigured(("TEST_DATABASE_URL" if test else "DATABASE_URL") + " is not set (see .env)")
    key = (bool(test), raw)
    with _lock:
        eng = _engines.get(key)
        if eng is None:
            eng = _engines[key] = make_engine(raw)
    return eng


def available(test=False) -> bool:
    """True when the database answers SELECT 1 (within DB_CONNECT_TIMEOUT, default 3 s)."""
    if not configured(test):
        return False
    try:
        with engine(test).connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def dispose_all():
    with _lock:
        for eng in _engines.values():
            eng.dispose()
        _engines.clear()


# ---------- experiment log tables (foundation-owned) ----------
_COMMON_DDL = """
  `id` BIGINT NOT NULL AUTO_INCREMENT,
  `ts` DATETIME(6) NOT NULL COMMENT 'UTC',
  `mvp` VARCHAR(32) NULL,
  `run_id` VARCHAR(128) NULL,
  `step` VARCHAR(191) NULL,{cols}
  `extra` JSON NULL,
  PRIMARY KEY (`id`),
  KEY `ix_{name}_run_ts` (`run_id`, `ts`),
  KEY `ix_{name}_ts` (`ts`)
"""
_TABLE_OPTS = " ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"
_KIND_DDL = {
    "nm_llm_calls": """
  `model` VARCHAR(64) NULL,
  `ok` TINYINT(1) NULL,
  `fake` TINYINT(1) NULL,
  `tokens_in` INT NULL,
  `tokens_out` INT NULL,
  `tokens_thinking` INT NULL,
  `cost_usd` DECIMAL(14,6) NULL,
  `latency_ms` INT NULL,
  `finish_reason` VARCHAR(32) NULL,
  `http` INT NULL,
  `error` TEXT NULL,""",
    "nm_stevie_calls": """
  `method` VARCHAR(8) NULL,
  `path` VARCHAR(512) NULL,
  `status` INT NULL,
  `latency_ms` INT NULL,
  `ok` TINYINT(1) NULL,
  `error` TEXT NULL,""",
    "nm_events": "",
}

metadata = MetaData()


def _table(name, *cols):
    return Table(name, metadata, Column("id", BigInteger, primary_key=True, autoincrement=True),
                 Column("ts", DATETIME(fsp=6), nullable=False), Column("mvp", String(32)),
                 Column("run_id", String(128)), Column("step", String(191)), *cols, Column("extra", JSON))


LLM_CALLS = _table("nm_llm_calls", Column("model", String(64)), Column("ok", Boolean), Column("fake", Boolean),
                   Column("tokens_in", Integer), Column("tokens_out", Integer), Column("tokens_thinking", Integer),
                   Column("cost_usd", Numeric(14, 6, asdecimal=False)), Column("latency_ms", Integer),
                   Column("finish_reason", String(32)), Column("http", Integer), Column("error", Text))
STEVIE_CALLS = _table("nm_stevie_calls", Column("method", String(8)), Column("path", String(512)),
                      Column("status", Integer), Column("latency_ms", Integer), Column("ok", Boolean),
                      Column("error", Text))
EVENTS = _table("nm_events")
LOG_TABLES = {"llm_calls": LLM_CALLS, "stevie_calls": STEVIE_CALLS, "events": EVENTS}  # logs kind -> table


def log_table_ddl():
    return {name: f"CREATE TABLE IF NOT EXISTS `{name}` ({_COMMON_DDL.format(cols=cols, name=name)}){_TABLE_OPTS}"
            for name, cols in _KIND_DDL.items()}


def ensure_log_tables(eng):
    """Create the three experiment log tables if they do not exist (safe to call repeatedly and concurrently)."""
    with eng.begin() as conn:
        for ddl in log_table_ddl().values():
            conn.execute(text(ddl))
