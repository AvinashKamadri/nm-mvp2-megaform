"""Foundation sync check: both MVP repos must carry a byte-identical foundation/ folder.

From a repo root:
  .venv/Scripts/python -m foundation.tools.check_foundation_sync                  write FOUNDATION_MANIFEST.json
  .venv/Scripts/python -m foundation.tools.check_foundation_sync --check          exit 1 if foundation/ differs
                                                                                  from the manifest
  .venv/Scripts/python -m foundation.tools.check_foundation_sync --compare <other repo root>
                                                                                  exit 1 if the two folders differ
The manifest holds a sha256 per file under foundation/ (skipping __pycache__ and *.pyc); no timestamps, so the
two repos' manifests are identical when their folders are.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

MANIFEST_NAME = "FOUNDATION_MANIFEST.json"
SKIP_DIRS = {"__pycache__", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".pyo"}
DEFAULT_REPO = Path(__file__).resolve().parents[2]


def file_hashes(foundation_dir) -> dict:
    root = Path(foundation_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"no foundation folder at {root}")
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(part in SKIP_DIRS for part in rel.parts) or p.suffix in SKIP_SUFFIXES:
            continue
        out[rel.as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def build_manifest(repo) -> dict:
    foundation = Path(repo) / "foundation"
    files = file_hashes(foundation)
    version_file = foundation / "VERSION"
    version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else ""
    return {"algorithm": "sha256", "root": "foundation", "version": version, "file_count": len(files),
            "files": files}


def manifest_text(manifest) -> str:
    return json.dumps(manifest, indent=1, sort_keys=True) + "\n"


def write_manifest(repo) -> Path:
    path = Path(repo) / MANIFEST_NAME
    path.write_text(manifest_text(build_manifest(repo)), encoding="utf-8", newline="\n")
    return path


def diff_files(a: dict, b: dict, a_name="manifest", b_name="folder") -> list:
    out = [f"only in {a_name}: {k}" for k in sorted(a.keys() - b.keys())]
    out += [f"only in {b_name}: {k}" for k in sorted(b.keys() - a.keys())]
    out += [f"differs: {k}" for k in sorted(a.keys() & b.keys()) if a[k] != b[k]]
    return out


def check(repo) -> list:
    path = Path(repo) / MANIFEST_NAME
    if not path.exists():
        return [f"no {MANIFEST_NAME} at {Path(repo).resolve()}"]
    recorded = json.loads(path.read_text(encoding="utf-8")).get("files") or {}
    return diff_files(recorded, file_hashes(Path(repo) / "foundation"))


def compare(repo_a, repo_b) -> list:
    return diff_files(file_hashes(Path(repo_a) / "foundation"), file_hashes(Path(repo_b) / "foundation"),
                      str(Path(repo_a).resolve()), str(Path(repo_b).resolve()))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", default=str(DEFAULT_REPO), help="repo root (default: the repo holding this file)")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="exit 1 if foundation/ differs from the manifest")
    g.add_argument("--compare", metavar="OTHER_REPO_ROOT", help="exit 1 if the other repo's foundation/ differs")
    args = ap.parse_args(argv)
    if args.check:
        problems = check(args.repo)
        print("foundation matches the manifest" if not problems else "\n".join(problems))
        return 1 if problems else 0
    if args.compare:
        problems = compare(args.repo, args.compare)
        print("foundation folders are identical" if not problems else "\n".join(problems))
        return 1 if problems else 0
    path = write_manifest(args.repo)
    print(f"wrote {path} ({build_manifest(args.repo)['file_count']} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
