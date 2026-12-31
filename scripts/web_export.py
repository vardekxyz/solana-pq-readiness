"""Export reviewed Git blobs for offline site builds, without reading the worktree."""

import argparse
import hashlib
import io
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FILES = Path(__file__).with_name("web_inputs_v1.txt").read_text().splitlines()
CHECKS = {
    "scoreboard": {"off_curve", "wire_limit", "crypto_assumptions", "txv2_config", "sdk_readiness"},
    "constellation": {"fee_efficiency", "dynamic_compute", "expiry_retry", "routing", "bundle_ordering"},
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value)


def validate_index(name, data):
    require(name in CHECKS and isinstance(data, dict), "Unknown index")
    stamp = data.get("generated_at")
    require(isinstance(stamp, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", stamp),
            "Expected UTC generated_at")
    datetime.fromisoformat(stamp)
    rows = data.get("repos")
    require(isinstance(rows, list) and rows and type(data.get("total_repos")) is int
            and len(rows) == data["total_repos"], "Incorrect repository count")
    seen = set()
    for row in rows:
        require(isinstance(row, dict), "Invalid row")
        repo = row.get("repo")
        require(isinstance(repo, str) and re.fullmatch(r"[\w.-]+/[\w.-]+", repo)
                and repo.lower() not in seen, "Invalid or duplicate repository")
        seen.add(repo.lower())
        require(sha(row.get("head_sha")), f"Invalid revision for {repo}")
        require(type(row.get("score")) is int and 0 <= row["score"] <= 100, f"Invalid score for {repo}")
        if name == "scoreboard":
            require(row.get("runtime_status") in ("PASSED", "FAILED", "PARTIAL", "UNTESTED"),
                    f"Invalid runtime status for {repo}")
        checks = row.get("checks")
        require(isinstance(checks, dict) and checks.keys() == CHECKS[name], f"Invalid checks for {repo}")
        for check in checks.values():
            require(isinstance(check, dict) and type(check.get("points")) is int
                    and check["points"] in (0, 10, 20)
                    and check.get("status") in ("PASS", "PARTIAL", "FAIL", "UNOBSERVED")
                    and isinstance(check.get("evidence"), list)
                    and all(isinstance(check.get(k), str) for k in ("summary", "fix")),
                    f"Invalid check for {repo}")


def manifest(root, revision):
    require(sha(revision), "Expected full commit SHA")
    files, indexes = {}, {}
    for path in FILES:
        content = (root / path).read_bytes()
        files[path] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        if path.endswith(".json"):
            json.loads(content)
    for name in CHECKS:
        data = json.loads((root / f"data/{name}.json").read_bytes())
        validate_index(name, data)
        indexes[name] = {key: data[key] for key in ("generated_at", "total_repos")}
    return {"schemaVersion": 1, "revision": revision, "files": files, "indexes": indexes}


def verify(root, revision):
    require(root.is_dir() and not root.is_symlink(), "Invalid export directory")
    actual = set()
    for path in root.rglob("*"):
        require(not path.is_symlink(), "Unexpected symlink")
        if not path.is_dir():
            require(path.is_file(), "Invalid file")
            actual.add(path.relative_to(root).as_posix())
    require(actual == {*FILES, "manifest.json"}, "Unexpected or missing export files")
    expected = manifest(root, revision)
    received = json.loads((root / "manifest.json").read_bytes())
    require(json.dumps(received, sort_keys=True) == json.dumps(expected, sort_keys=True),
            "Export manifest mismatch")
    blobs = tracked_inputs(revision)
    ids = subprocess.check_output(
        ["git", "hash-object", "--no-filters", "--", *(str((root / p).resolve()) for p in blobs)],
        cwd=ROOT, text=True,
    ).splitlines()
    require(ids == list(blobs.values()), "Files differ from source revision")
    return received


def tracked_inputs(revision):
    require(sha(revision), "Expected full commit SHA")

    kind = subprocess.run(["git", "cat-file", "-t", revision], cwd=ROOT,
                          capture_output=True, text=True)
    require(kind.returncode == 0 and kind.stdout.strip() == "commit", "Expected a Git commit")
    tree = subprocess.check_output(["git", "ls-tree", "-r", revision, "--", *FILES], cwd=ROOT)
    blobs = {}
    for line in tree.decode().splitlines():
        info, path = line.split("\t", 1)
        mode, kind, oid = info.split()
        require(mode in ("100644", "100755") and kind == "blob", "Expected regular Git file")
        blobs[path] = oid
    require(blobs.keys() == set(FILES), "Missing tracked input")
    return blobs


def export(revision, dest):
    require(not dest.exists() and not dest.is_symlink(), "Destination must be new")
    blobs = tracked_inputs(revision)
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "v1"
        requests = "".join(oid + "\n" for oid in blobs.values()).encode()
        batch = io.BytesIO(subprocess.check_output(
            ["git", "cat-file", "--batch"], cwd=ROOT, input=requests))
        for path, oid in blobs.items():
            obj, kind, size = batch.readline().decode().split()
            require(obj == oid and kind == "blob", "Unexpected Git response")
            payload = batch.read(int(size))
            require(batch.read(1) == b"\n", "Incomplete Git response")
            target = stage / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
        content = json.dumps(manifest(stage, revision), indent=2, sort_keys=True)
        (stage / "manifest.json").write_text(content + "\n")
        verify(stage, revision)
        stage.rename(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["export", "verify"])
    parser.add_argument("revision")
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "export":
        export(args.revision, args.directory)
    else:
        verify(args.directory, args.revision)
