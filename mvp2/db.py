"""MVP 2's database access in one small module: MySQL through SQLAlchemy 2 + PyMySQL.

Org-wide rule: all stored data lives in MySQL (no SQLite). The app uses DATABASE_URL (database nm_mvp2),
the tests TEST_DATABASE_URL (nm_mvp2_test); both come from the git-ignored .env and are never printed.
The schema is managed by Alembic migrations in mvp2/migrations (version table mvp2_alembic_version).

The engine itself comes from the shared `foundation.db.engine()` (identical settings in both MVPs).
"""
import os
import threading
from pathlib import Path

from sqlalchemy import (JSON, BigInteger, Boolean, Column, Double, Index, Integer, LargeBinary, MetaData, String,
                        Table, Text, create_engine)
from sqlalchemy.dialects import mysql

from foundation import config  # noqa: F401  (loads the repo's .env into the environment)

MIGRATIONS = Path(__file__).resolve().parent / "migrations"
VERSION_TABLE = "mvp2_alembic_version"

metadata = MetaData()
_TBL = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}
LongText = Text().with_variant(mysql.MEDIUMTEXT(), "mysql")
Blob = LargeBinary().with_variant(mysql.LONGBLOB(), "mysql")

sessions = Table(
    "mvp2_sessions", metadata,
    Column("id", String(64), primary_key=True),
    Column("created_at", Double, nullable=False),
    Column("updated_at", Double, nullable=False),
    Column("mode", String(16), nullable=False),
    Column("flow", JSON), Column("entry", JSON), Column("metrics", JSON), Column("matches", JSON), Column("l1", JSON),
    **_TBL)

facts = Table(
    "mvp2_facts", metadata,
    Column("session_id", String(64), primary_key=True),
    Column("qid", String(32), primary_key=True),
    Column("value", JSON),
    Column("status", String(16), nullable=False),
    Column("source", String(16), nullable=False),
    Column("approved", Boolean, nullable=False, default=True),
    Column("updated_at", Double, nullable=False),
    **_TBL)

drafts = Table(
    "mvp2_drafts", metadata,
    Column("id", String(32), primary_key=True),
    Column("session_id", String(64), nullable=False),
    Column("code", String(16), nullable=False),
    Column("form_id", Integer, nullable=False),
    Column("status", String(24), nullable=False),
    Column("fields", JSON),
    Column("nomination_id", BigInteger),
    Column("category_id", BigInteger),
    Column("verify", JSON),
    Column("created_at", Double, nullable=False),
    Column("updated_at", Double, nullable=False),
    Index("ix_mvp2_drafts_session", "session_id"),
    **_TBL)

messages = Table(
    "mvp2_messages", metadata,
    Column("id", BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql"), primary_key=True,
           autoincrement=True),
    Column("session_id", String(64), nullable=False),
    Column("ts", Double, nullable=False),
    Column("role", String(8), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("text", LongText),
    Column("meta", JSON),
    Index("ix_mvp2_messages_session", "session_id", "id"),
    **_TBL)

files = Table(
    "mvp2_files", metadata,
    Column("id", String(32), primary_key=True),
    Column("session_id", String(64), nullable=False),
    Column("kind", String(8), nullable=False),
    Column("name", String(255), nullable=False),
    Column("filename", String(255)),
    Column("url", String(2048)),
    Column("content", Blob),
    Column("created_at", Double, nullable=False),
    Index("ix_mvp2_files_session", "session_id"),
    **_TBL)

ALL_TABLES = [messages, files, drafts, facts, sessions]

_engines = {}
_migrated = set()
_lock = threading.Lock()


def database_url(test=False):
    var = "TEST_DATABASE_URL" if test else "DATABASE_URL"
    url = os.environ.get(var)
    if not url:
        raise RuntimeError(f"{var} is not set; put it in the repo's git-ignored .env")
    return url


def engine(test=False):
    """The SQLAlchemy engine for the app (or, with test=True, for the test database): the shared
    foundation's cached engine (PyMySQL, utf8mb4, strict SQL mode, pre-ping, TLS when DB_SSL_CA is set)."""
    from foundation import db as foundation_db
    return foundation_db.engine(test)


def standalone_engine(test=False):
    """Fallback without the foundation (kept for tools only)."""
    key = "test" if test else "app"
    with _lock:
        if key not in _engines:
            _engines[key] = create_engine(database_url(test), pool_pre_ping=True, pool_recycle=3600)
        return _engines[key]


def alembic_config(connection=None):
    from alembic.config import Config
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["connection"] = connection
    return cfg


def migrate(eng=None, revision="head"):
    """Bring the schema to `revision` with Alembic (idempotent)."""
    from alembic import command
    eng = eng or engine()
    with eng.begin() as conn:
        command.upgrade(alembic_config(conn), revision)


def downgrade(eng, revision="base"):
    from alembic import command
    with eng.begin() as conn:
        command.downgrade(alembic_config(conn), revision)


def ensure_schema(eng):
    """Run migrations once per engine per process (MVP2_AUTO_MIGRATE=0 turns this off)."""
    if os.environ.get("MVP2_AUTO_MIGRATE", "1") == "0":
        return
    key = id(eng)
    with _lock:
        if key in _migrated:
            return
    migrate(eng)
    with _lock:
        _migrated.add(key)
