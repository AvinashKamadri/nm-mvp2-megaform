"""Timestamps as DOUBLE: MySQL FLOAT is single precision (about two minutes of resolution on epoch seconds),
which made ordering by created_at unreliable.

Revision ID: 0002_double_timestamps
Revises: 0001_initial
Create Date: 2026-11-26
"""
import sqlalchemy as sa
from alembic import op

revision = "0002_double_timestamps"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

COLUMNS = [("mvp2_sessions", "created_at"), ("mvp2_sessions", "updated_at"), ("mvp2_facts", "updated_at"),
           ("mvp2_drafts", "created_at"), ("mvp2_drafts", "updated_at"), ("mvp2_messages", "ts"),
           ("mvp2_files", "created_at")]


def upgrade():
    for table, col in COLUMNS:
        op.alter_column(table, col, type_=sa.Double(), existing_type=sa.Float(), existing_nullable=False)


def downgrade():
    for table, col in COLUMNS:
        op.alter_column(table, col, type_=sa.Float(), existing_type=sa.Double(), existing_nullable=False)
