import hashlib
from pathlib import Path

from foundation.tools import check_foundation_sync as sync

REPO = Path(__file__).resolve().parents[2]
FILES = {"VERSION": b"1.0.0\n", "x.py": b"print(1)\n", "snapshot/s.json": b"{}",
         "__pycache__/x.cpython-312.pyc": b"\0", "tools/__pycache__/y.cpython-312.pyc": b"\0", "z.pyc": b"\0"}


def make_repo(root, files=FILES):
    for rel, content in files.items():
        p = root / "foundation" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    return root


def test_manifest_hashes_every_file_but_caches(tmp_path):
    m = sync.build_manifest(make_repo(tmp_path / "a"))
    assert set(m["files"]) == {"VERSION", "x.py", "snapshot/s.json"}
    assert m["files"]["x.py"] == hashlib.sha256(b"print(1)\n").hexdigest()
    assert m["version"] == "1.0.0" and m["file_count"] == 3 and m["algorithm"] == "sha256"


def test_write_then_check(tmp_path):
    repo = make_repo(tmp_path / "a")
    path = sync.write_manifest(repo)
    assert path == repo / "FOUNDATION_MANIFEST.json"
    assert sync.check(repo) == [] and sync.main(["--repo", str(repo), "--check"]) == 0
    (repo / "foundation" / "x.py").write_bytes(b"print(2)\n")
    (repo / "foundation" / "new.py").write_bytes(b"")
    (repo / "foundation" / "snapshot" / "s.json").unlink()
    assert sync.check(repo) == ["only in manifest: snapshot/s.json", "only in folder: new.py", "differs: x.py"]
    assert sync.main(["--repo", str(repo), "--check"]) == 1


def test_missing_manifest_fails_the_check(tmp_path):
    repo = make_repo(tmp_path / "a")
    assert sync.check(repo)[0].startswith("no FOUNDATION_MANIFEST.json")
    assert sync.main(["--repo", str(repo), "--check"]) == 1


def test_manifests_are_deterministic(tmp_path):
    a, b = make_repo(tmp_path / "a"), make_repo(tmp_path / "b")
    sync.write_manifest(a)
    sync.write_manifest(b)
    assert (a / "FOUNDATION_MANIFEST.json").read_bytes() == (b / "FOUNDATION_MANIFEST.json").read_bytes()


def test_compare_two_repos(tmp_path):
    a, b = make_repo(tmp_path / "a"), make_repo(tmp_path / "b")
    assert sync.compare(a, b) == [] and sync.main(["--repo", str(a), "--compare", str(b)]) == 0
    (b / "foundation" / "x.py").write_bytes(b"changed\n")
    assert sync.compare(a, b) == ["differs: x.py"]
    assert sync.main(["--repo", str(a), "--compare", str(b)]) == 1


def test_this_repo_matches_its_manifest():
    assert sync.check(REPO) == [], "foundation/ changed: regenerate FOUNDATION_MANIFEST.json in BOTH repos"
