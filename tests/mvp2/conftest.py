"""MVP 2 test setup: repo on sys.path, logs in a temp dir, the real MySQL test database (TEST_DATABASE_URL,
migrated with Alembic and wiped after every test), and a recording fake model through gateway.set_fake."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("NM_MVP", "mvp2")

from foundation import config, gateway  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    from mvp2 import ai, meter
    ai.STATUS.clear()
    meter.clear_cache()
    yield
    gateway.set_fake(None)


def _wipe(eng):
    from sqlalchemy import delete
    from mvp2 import db
    with eng.begin() as c:
        for t in db.ALL_TABLES:
            c.execute(delete(t))


@pytest.fixture(scope="session")
def test_engine():
    """The real MySQL test database: migrated from scratch once, emptied again at the end."""
    from foundation import logs
    from mvp2 import db
    eng = db.engine(test=True)
    logs.use_engine(eng)          # the foundation's test hook: log rows go to the test database, not the app's
    db.downgrade(eng, "base")
    db.migrate(eng)
    yield eng
    logs.use_engine(None)
    _wipe(eng)
    db.downgrade(eng, "base")
    from sqlalchemy import text
    with eng.begin() as c:
        c.execute(text(f"DROP TABLE IF EXISTS {db.VERSION_TABLE}"))
    eng.dispose()


@pytest.fixture(scope="session", autouse=True)
def _logs_to_test_db(test_engine):
    """Every test (not only those using the store) logs into the test database."""
    yield


@pytest.fixture
def store(test_engine):
    from mvp2.store import Store
    s = Store(test_engine)
    yield s
    _wipe(test_engine)


@pytest.fixture
def calls():
    """Install a recording fake model. Usage: calls.use(fn) -> calls.steps lists every step name."""
    class Rec:
        def __init__(self):
            self.steps = []
            self.prompts = []

        def use(self, fn):
            def wrapped(step, messages, system, schema, tools):
                self.steps.append(step)
                self.prompts.append(messages[-1]["text"] if messages else "")
                return fn(step, messages, system, schema, tools)
            gateway.set_fake(wrapped)
            return self
    return Rec()


@pytest.fixture
def profiles():
    return {p["id"]: p for p in json.loads((ROOT / "foundation" / "testdata" / "profiles.json")
                                           .read_text(encoding="utf-8"))["profiles"]}


@pytest.fixture
def l1():
    """A real foundation.stevie.L1Client running on the fake L1 transport (tests/mvp2/l1fake.py)."""
    from foundation import stevie
    from l1fake import FakeL1Transport

    def make(up=True, run_id="mvp2-test-l1"):
        t = FakeL1Transport(up=up)
        c = stevie.L1Client(run_id=run_id, transport=t)
        c.fake = t
        return c
    return make
