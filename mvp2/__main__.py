"""`python -m mvp2` starts the web app with uvicorn (StevieIntel convention: services run as `python -m <pkg>`).
`python -m mvp2 migrate` brings the MySQL schema (DATABASE_URL) to the latest Alembic revision.

Settings (environment variables, or the repo's git-ignored .env): MVP2_HOST (default 127.0.0.1),
MVP2_PORT (default 8102), DATABASE_URL, MVP2_AUTO_MIGRATE (default 1), plus the foundation's NM_MVP,
GEMINI_*, L1_BASE_URL, NM_LOG_DIR (see README.md).
"""
import os
import sys

from foundation import config  # noqa: F401  (loads the repo's .env into the environment first)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["migrate"]:
        from . import db
        db.migrate(db.engine())
        print("MVP 2 schema is at the latest migration.")
        return 0
    import uvicorn
    uvicorn.run("mvp2.app:app", host=os.environ.get("MVP2_HOST", "127.0.0.1"),
                port=int(os.environ.get("MVP2_PORT", "8102")), log_level=os.environ.get("MVP2_LOG_LEVEL", "info"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
