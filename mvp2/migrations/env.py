"""Alembic environment for MVP 2's own MySQL schema.

Run through `python -m mvp2 migrate` (uses DATABASE_URL), or programmatically via mvp2.db.migrate(engine),
or with the Alembic CLI:  .venv/Scripts/alembic -c mvp2/alembic.ini upgrade head
The database URL always comes from the environment (.env); it is never written into a config file.
"""
from alembic import context

from mvp2 import db

config = context.config


def _run(connection):
    context.configure(connection=connection, target_metadata=db.metadata, version_table=db.VERSION_TABLE,
                      compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline():
    context.configure(url=db.database_url(), target_metadata=db.metadata, version_table=db.VERSION_TABLE,
                      literal_binds=True, dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    with db.engine().begin() as conn:
        _run(conn)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
