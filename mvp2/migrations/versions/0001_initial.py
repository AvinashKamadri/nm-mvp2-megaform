"""MVP 2 initial schema: sessions, facts, drafts, chat messages, supporting files (utf8mb4).

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-26
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

TBL = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def upgrade():
    op.create_table(
        "mvp2_sessions",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.Column("updated_at", sa.Float, nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("flow", sa.JSON), sa.Column("entry", sa.JSON), sa.Column("metrics", sa.JSON),
        sa.Column("matches", sa.JSON), sa.Column("l1", sa.JSON),
        **TBL)
    op.create_table(
        "mvp2_facts",
        sa.Column("session_id", sa.String(64), primary_key=True),
        sa.Column("qid", sa.String(32), primary_key=True),
        sa.Column("value", sa.JSON),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("approved", sa.Boolean, nullable=False),
        sa.Column("updated_at", sa.Float, nullable=False),
        **TBL)
    op.create_table(
        "mvp2_drafts",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("form_id", sa.Integer, nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("fields", sa.JSON),
        sa.Column("nomination_id", sa.BigInteger),
        sa.Column("category_id", sa.BigInteger),
        sa.Column("verify", sa.JSON),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.Column("updated_at", sa.Float, nullable=False),
        **TBL)
    op.create_index("ix_mvp2_drafts_session", "mvp2_drafts", ["session_id"])
    op.create_table(
        "mvp2_messages",
        sa.Column("id", mysql.BIGINT(unsigned=True), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("ts", sa.Float, nullable=False),
        sa.Column("role", sa.String(8), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("text", mysql.MEDIUMTEXT),
        sa.Column("meta", sa.JSON),
        **TBL)
    op.create_index("ix_mvp2_messages_session", "mvp2_messages", ["session_id", "id"])
    op.create_table(
        "mvp2_files",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("session_id", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("filename", sa.String(255)),
        sa.Column("url", sa.String(2048)),
        sa.Column("content", mysql.LONGBLOB),
        sa.Column("created_at", sa.Float, nullable=False),
        **TBL)
    op.create_index("ix_mvp2_files_session", "mvp2_files", ["session_id"])


def downgrade():
    for t in ("mvp2_files", "mvp2_messages", "mvp2_drafts", "mvp2_facts", "mvp2_sessions"):
        op.drop_table(t)
