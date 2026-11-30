"""Run pytest against a separate test database (nm_mvp2_fixtest) without printing any URL.

    .venv/Scripts/python tests/mvp2/run_fixtest.py [pytest args...]

Builds TEST_DATABASE_URL from DATABASE_URL in the repo's .env with the database name swapped. Never prints it.
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from foundation import config  # noqa: E402,F401  (loads .env)
from sqlalchemy.engine import make_url  # noqa: E402

DB_NAME = os.environ.get("MVP2_FIXTEST_DB", "nm_mvp2_fixtest")
url = make_url(os.environ["DATABASE_URL"]).set(database=DB_NAME)
os.environ["TEST_DATABASE_URL"] = url.render_as_string(hide_password=False)

import pytest  # noqa: E402

sys.exit(pytest.main(sys.argv[1:] or ["tests/mvp2", "-q", "-p", "no:cacheprovider"]))
