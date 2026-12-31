"""Project-owned verification diagnostics. These do not measure signing."""

import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from compat.probe_process import run_bounded

COMPAT = Path(__file__).resolve().parents[1]
SUITE_SHA256 = "cc5f766b5a1432b82c18b50c4206ba2fa868692c2d8603ba90824269a85da0a4"
# Only reviewed direct release adapters belong here. Never infer a verifier
# from a carrier, a shared dependency or the reference implementation.
VERIFIERS = {
    "pq402/pq402": ("pq402", "@pq402xyz/sdk", "0.11.1",
                    "2cdf3d3762b67d6d2a046273df94c646c4315c932306697280a890463fd8aff7"),
}


def validate_report(report, vectors, status):
    if not isinstance(report, dict) or not isinstance(report.get("outcomes"), list):
        raise ValueError("Missing verifier outcomes")
    if set(report) != {"tested", "passed", "positive_passed", "negative_rejected", "outcomes"}:
        raise ValueError("Unexpected verifier fields")
    positives = negatives = 0
    for vector, row in zip(vectors, report["outcomes"], strict=True):
        if (not isinstance(row, dict) or row.get("vector") != vector["vector"]
                or row.get("expected") != vector["expected"]
                or type(row.get("bytes")) is not int or row["bytes"] != vector["bytes"]
                or row.get("result") not in ("verified", "rejected", "error")
                or set(row) - {"vector", "expected", "bytes", "result", "error"}
                or ("error" in row) != (row["result"] == "error")
                or ("error" in row and (not isinstance(row["error"], str) or not row["error"].strip()))):
            raise ValueError("Invalid verifier outcome")
        positives += vector["expected"] == "verify" and row["result"] == "verified"
        negatives += vector["expected"] == "reject" and row["result"] == "rejected"
    counts = dict(tested=len(vectors), passed=positives + negatives,
                  positive_passed=positives, negative_rejected=negatives)
    if any(type(report.get(key)) is not int or report[key] != n for key, n in counts.items()):
        raise ValueError("Verifier totals disagree with outcomes")
    if status != int(counts["tested"] != counts["passed"]):
        raise ValueError("Verifier exit status disagrees with outcomes")


def release_inputs(repo):
    repo = repo.lower()
    if repo not in VERIFIERS:
        raise ValueError(f"No registered release verifier for {repo}")
    folder, package, version, lock_digest = VERIFIERS[repo]
    project = json.loads((COMPAT / "projects.json").read_text())[repo]
    if (project["package"] != package or project["version"] != version
            or project.get("source_built") or "commit" in project):
        raise ValueError("Verifier differs from the direct release reader")
    inputs = [COMPAT / folder / name for name in ("package.json", "package-lock.json", "verify.mjs")]
    inputs += [COMPAT / "pq" / name for name in ("project.mjs", "run.mjs", "codec.mjs")]
    inputs.append(COMPAT / "pq-vectors.json")
    files = {path.name: path.read_bytes() for path in inputs}
    digests = {name: sha256(data).hexdigest() for name, data in files.items()}
    if digests["pq-vectors.json"] != SUITE_SHA256 or digests["package-lock.json"] != lock_digest:
        raise ValueError("PQ fixture or release lock differs from the reviewed inputs")
    locked = json.loads(files["package-lock.json"])["packages"]["node_modules/" + package]
    if locked["version"] != version or json.loads(files["package.json"])["dependencies"].get(package) != version:
        raise ValueError("Wrong verifier package version")

    return files, {
        "project": repo, "package": package, "version": version,
        "integrity": locked["integrity"], "inputs_sha256": digests,
        "operation": "verification_only", "scored": False,
    }


def verify_project(repo):
    files, identity = release_inputs(repo)
    with TemporaryDirectory(prefix="solpq-verify-") as directory:
        for name, data in files.items():
            (Path(directory) / name).write_bytes(data)
        install = run_bounded(
            ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
            cwd=directory, timeout=300, label=f"{repo} dependency install",
        )
        if install.returncode:
            raise ValueError(f"{repo}: dependency install failed")
        done = run_bounded(["node", "project.mjs"], cwd=directory, timeout=120, label=f"{repo} verifier")
    if done.returncode not in (0, 1) or not done.stdout.strip():
        raise ValueError("Verifier failed to produce a report")
    report = json.loads(done.stdout)
    validate_report(report, json.loads(files["pq-vectors.json"])["vectors"], done.returncode)
    return {
        **identity, "tested_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "report": report,
    }, done.returncode


def matches_baseline(receipt):
    """Neither an edited baseline nor a matching report can establish release identity."""
    if not isinstance(receipt, dict):
        return False
    repo = receipt.get("project")
    if not isinstance(repo, str) or repo not in VERIFIERS:
        return False
    files, identity = release_inputs(repo)
    if set(receipt) != {*identity, "report", "tested_at"}:
        return False
    if any(receipt[key] != value for key, value in identity.items()) or receipt["scored"] is not False:
        return False
    try:
        stamp = datetime.fromisoformat(receipt["tested_at"])
        if stamp.tzinfo is None:
            return False
        report = receipt["report"]
        validate_report(report, json.loads(files["pq-vectors.json"])["vectors"],
                        int(report["tested"] != report["passed"]))
    except (ValueError, KeyError, TypeError):
        return False
    folder = VERIFIERS[repo][0]
    baseline = json.loads((COMPAT / folder / "verification.json").read_text())
    observed = {k: v for k, v in receipt.items() if k != "tested_at"}
    # JSON comparison keeps booleans distinct from integer counts.
    return json.dumps(observed, sort_keys=True) == json.dumps(baseline, sort_keys=True)
