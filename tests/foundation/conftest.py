"""Shared fixtures for the foundation tests (identical in both repos). Offline and deterministic:
logs go to a temp folder (never to MySQL), the network is blocked, the Gemini key file is never read.
Only test_foundation_db.py talks to MySQL, through TEST_DATABASE_URL, and skips itself when MySQL is unreachable.
Test files carry a test_foundation_ prefix so they never clash with the MVPs' own test modules."""
import json
import sys
from pathlib import Path

import pytest
import requests

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from foundation import config, gateway, logs  # noqa: E402


def _no_network(*args, **kwargs):
    raise AssertionError("network access is disabled in the foundation tests")


@pytest.fixture(autouse=True)
def _offline(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(config, "GEMINI_API_KEY_FILE", str(tmp_path / "no-key-here.txt"))
    monkeypatch.setenv("NM_LOG_DB", "0")
    monkeypatch.delenv("NM_FAKE_MODEL", raising=False)
    monkeypatch.setattr(requests, "post", _no_network)
    monkeypatch.setattr(requests.Session, "request", _no_network)
    logs.use_engine(None)
    gateway.set_fake(None)
    gateway._spend.clear()
    yield
    logs.use_engine(None)
    gateway.set_fake(None)
    gateway._spend.clear()


@pytest.fixture(scope="session")
def profiles():
    data = json.loads((REPO / "foundation" / "testdata" / "profiles.json").read_text(encoding="utf-8"))
    return {p["id"]: p for p in data["profiles"]}


@pytest.fixture
def log_lines():
    def read(kind):
        p = config.LOG_DIR / f"{kind}.jsonl"
        if not p.exists():
            return []
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
    return read
