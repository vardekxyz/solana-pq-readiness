"""Log advisory job predictions. Never select or skip CI tests."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPLAY = ("native", "node", "rust", "stream")
ALL = ("payment", "site", "verify", *REPLAY)
PAYMENT_TESTS = {f"compat/apps/{name}.test.mjs" for name in ("fee-rounding", "lifi", "pinned-source", "squads")}


def predict(paths):
    """Only specialize known leaf changes. Unknown or mixed inputs widen coverage."""
    jobs = set()
    for path in paths:
        if path in PAYMENT_TESTS:
            jobs.add("payment")
        elif path == "compat/apps/snap.test.mjs":
            jobs.add("node")
        elif path in ("app/interop/Downstream.tsx", "app/interop.json/route.ts"):
            jobs.update(("site", *REPLAY))
        elif ((path.startswith("app/") and path.endswith((".tsx", ".css")))
              or (path.startswith("tests/") and path.endswith(".spec.ts"))):
            jobs.add("site")
        elif path == "tests/test_ci_preflight.py":
            jobs.add("verify")
        else:
            return ALL
    return tuple(job for job in ALL if job in jobs) or ALL


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, timeout=10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", help="local base ref or pull request base SHA")
    parser.add_argument("--shadow", action="store_true", help="log committed changes only, without local checks")
    args = parser.parse_args()
    base = head = None
    jobs = ALL
    try:
        head = git("rev-parse", "HEAD").decode().strip()
        ref = git("rev-parse", "--verify", "--end-of-options", args.base + "^{commit}").decode().strip()
        base = git("merge-base", ref, head).decode().strip()
        target = [head] if args.shadow else []
        names = git("diff", "--no-renames", "--name-only", "-z", base, *target, "--")
        if not args.shadow:
            names += git("ls-files", "--others", "--exclude-standard", "-z")
        jobs = predict(names.decode().split("\0")[:-1])
    except (OSError, UnicodeError, subprocess.SubprocessError):
        if not args.shadow:
            print("Cannot determine local changes.", file=sys.stderr)
            return 2
        print("Change list unavailable. Predicting every job.", file=sys.stderr)
    print(json.dumps({"base": base, "head": head, "shadow_only": True,
                      "verify": [job for job in jobs if job not in REPLAY],
                      "downstream": [job for job in jobs if job in REPLAY]}, sort_keys=True), flush=True)
    if args.shadow:
        return 0
    if not base:
        return 2
    checks = [["git", "diff", "--check", base, "--"],
              [sys.executable, "-m", "unittest", "tests.test_ci_preflight", "tests.test_workflows"]]
    if any(job in REPLAY for job in jobs):
        checks.append([sys.executable, "-m", "unittest", "tests.test_downstream"])
    for command in checks:
        status = subprocess.run(command, cwd=ROOT).returncode
        if status:
            return status
    return 0


if __name__ == "__main__":
    sys.exit(main())
