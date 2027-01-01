#!/usr/bin/env python3
"""Run every test under tests/ in parallel worker processes.

This finds the same tests as `python3 -m unittest discover -s tests`. Each unit of work runs in
its own forked process: a whole class if it or its module has shared setup, otherwise one test.
The Lean extractor and score module are built once, before forking. Needs a system with fork (Linux or macOS).
"""

import argparse
import hashlib
import json
import multiprocessing
import os
import pickle
import signal
import sys
import tempfile
import time
import traceback
import unittest
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from multiprocessing.connection import wait
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Parts of the ids of slow tests, slowest first. They start first so they don't finish last.
SLOW = (
    "test_lean_rejects_every_planted_mistake",
    "test_constellation_check_preserves_ordered_dynamic_compute_evidence",
    "test_hostile_source_does_not_stall_the_scan",
)


def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def unit_key(test, index):
    cls = type(test)
    module = sys.modules[cls.__module__]
    if hasattr(module, "setUpModule") or hasattr(module, "tearDownModule"):
        return ("module", cls.__module__)
    for name in ("setUpClass", "tearDownClass"):
        method = getattr(cls, name)
        base = getattr(unittest.TestCase, name)
        if getattr(method, "__func__", method) is not getattr(base, "__func__", base):
            return ("class", cls)
    return ("test", index)


def make_units(tests):
    units = {}
    for index, test in enumerate(tests):
        units.setdefault(unit_key(test, index), []).append(test)

    def rank(unit):
        return min((i for i, part in enumerate(SLOW) for test in unit if part in test.id()), default=len(SLOW))

    return sorted(units.values(), key=rank)


class Result(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.ran = []
        self.skipped_holders = set()

    def startTest(self, test):
        super().startTest(test)
        self.ran.append(test.id())

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        if not isinstance(test, unittest.TestCase):
            self.skipped_holders.add(test.id())


def fixture_skipped(test, skipped_holders):
    if not skipped_holders:
        return False
    cls = type(test)
    return (
        f"setUpModule ({cls.__module__})" in skipped_holders
        or f"setUpClass ({unittest.util.strclass(cls)})" in skipped_holders
    )


def skip_reason(reason):
    if reason in ("uv is not installed", "needs node", "needs numpy and requests"):
        return reason
    if reason.startswith("Offline wheel build unavailable:"):
        return "Offline wheel build unavailable"
    return "other"


def work(unit, log, outcome):
    """Run one unit in a forked child and save what happened."""
    os.setpgid(0, 0)  # so that a timeout also stops any program the test started
    with open(log, "wb") as output:
        os.dup2(output.fileno(), 1)
        os.dup2(output.fileno(), 2)
    result = Result()
    unittest.TestSuite(unit).run(result)
    sys.stdout.flush()
    sys.stderr.flush()
    seen = set(result.ran)
    accounted = list(result.ran) + [
        test.id()
        for test in unit
        if test.id() not in seen and fixture_skipped(test, result.skipped_holders)
    ]
    data = {
        "ran": accounted,
        # Only report known categories. Build diagnostics can include local paths.
        "skipped": [
            (test.id(), skip_reason(reason)) for test, reason in result.skipped
        ],
        "expected_failures": len(result.expectedFailures),
        "problems": [
            (kind, test.id(), trace)
            for kind, found in (("ERROR", result.errors), ("FAIL", result.failures))
            for test, trace in found
        ] + [("UNEXPECTED SUCCESS", test.id(), "") for test in result.unexpectedSuccesses],
    }
    Path(outcome).write_bytes(pickle.dumps(data))


def kill(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()
    process.join()


def run(units, workers, timeout, folder):
    """Run the units and return the ids that ran, the counts and the problems."""
    context = multiprocessing.get_context("fork")
    waiting = list(enumerate(units))
    running = {}
    ran, skipped, expected_failures, problems = [], 0, 0, []
    previous_term = signal.getsignal(signal.SIGTERM)

    def handle_term(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, handle_term)
    try:
        while waiting or running:
            while waiting and len(running) < workers:
                number, unit = waiting.pop(0)
                log, outcome = folder / f"{number}.log", folder / f"{number}.result"
                process = context.Process(target=work, args=(unit, log, outcome))
                sys.stdout.flush()
                sys.stderr.flush()
                process.start()
                running[process.sentinel] = (process, unit, log, outcome, time.monotonic() + timeout)

            next_deadline = min(job[4] for job in running.values())
            ended = wait(list(running), max(0, next_deadline - time.monotonic()))
            now = time.monotonic()
            for sentinel, (process, unit, log, outcome, deadline) in list(running.items()):
                if sentinel not in ended and now < deadline:
                    continue
                del running[sentinel]
                names = ", ".join(test.id() for test in unit)
                found = []
                if sentinel not in ended:
                    kill(process)
                    found = [("HUNG", names, f"Stopped after {timeout:g} seconds.\n")]
                else:
                    process.join()
                    if process.exitcode == 0 and outcome.exists():
                        data = pickle.loads(outcome.read_bytes())
                        ran += data["ran"]
                        for test_id, reason in data["skipped"]:
                            print(f"Skipped {test_id}: {reason}")
                        skipped += len(data["skipped"])
                        expected_failures += data["expected_failures"]
                        found = data["problems"]
                    else:
                        found = [("CRASHED", names, f"The worker exited with code {process.exitcode}.\n")]
                if found:
                    output = log.read_text(errors="replace") if log.exists() else ""
                    for kind, name, trace in found:
                        print(f"{'=' * 70}\n{kind}: {name}\n{'-' * 70}\n{trace}")
                    if output:
                        print(f"Output of that worker:\n{output}")
                    sys.stdout.flush()
                problems += found
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        for job in running.values():
            kill(job[0])
    return ran, skipped, expected_failures, problems


# These modules invoke Lean directly or through scanner and publication helpers.
# All other modules run in the research checkout, with the same discovery inputs.
LEAN_MODULES = {
    "test_audit", "test_cli", "test_constellation", "test_lean_proofs",
    "test_refresh_prs", "test_rescan", "test_rescore", "test_runtime",
    "test_scan_coverage", "test_source", "test_verification",
}


def partition(units, shard):
    groups = {"scanner": [], "research": []}
    plan = []
    for unit in units:
        names = sorted(test.id() for test in unit)
        modules = {type(test).__module__ for test in unit}
        if len(modules) != 1:
            raise RuntimeError("Cannot partition a shared fixture across modules")
        owner = "scanner" if modules.pop() in LEAN_MODULES else "research"
        groups[owner].append(unit)
        plan.append((owner, names))
    if not all(groups.values()):
        raise RuntimeError("Empty CI partition")
    # Each VM independently discovers every ID and its fixture grouping. Only
    # exchange a digest. The required job also checks both process outcomes.
    digest = hashlib.sha256(json.dumps(sorted(plan)).encode()).hexdigest()
    return groups[shard], digest


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--timeout", type=float, default=300, help="seconds allowed for one unit")
    parser.add_argument("-v", "--verbose", action="store_true", help="list the id of every test that ran")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument("--scanner-fixtures", action="store_true", help="run pure scanner fixtures during CI setup")
    phase.add_argument("--after-scanner-fixtures", action="store_true", help="require the same job's fixture results")
    parser.add_argument("--ci-shard", choices=("scanner", "research"))
    args = parser.parse_args()
    if args.ci_shard and (args.scanner_fixtures or (args.ci_shard == "research" and args.after_scanner_fixtures)):
        parser.error("Only the scanner shard can consume earlier scanner fixtures")
    if args.workers < 1 or args.timeout <= 0:
        parser.error("--workers and --timeout must be positive")
    started = time.monotonic()

    # The warning filter set here ends with this block, as it does in unittest.
    with warnings.catch_warnings():
        return run_all(args, started)


def run_all(args, started):
    # Import and warn as `python3 -m unittest` does when run from the repository root.
    os.chdir(ROOT)
    root = str(ROOT)
    if sys.path and sys.path[0] == str(Path(__file__).resolve().parent):
        sys.path[0] = root
    elif root not in sys.path:
        sys.path.insert(0, root)
    if not sys.warnoptions:
        warnings.simplefilter("default")
    pattern = "test_audit.py" if args.scanner_fixtures else "test*.py"
    tests = list(flatten(unittest.defaultTestLoader.discover("tests", pattern=pattern)))
    if not tests:
        print("No tests found.")
        return 1

    units = make_units(tests)
    if args.ci_shard:
        units, digest = partition(units, args.ci_shard)
        tests = [test for unit in units for test in unit]
    earlier = []
    prior_skips = prior_expected = 0
    if args.scanner_fixtures or args.after_scanner_fixtures:
        # Keep class and module fixtures intact. Refuse to split a shared unit.
        fixtures, rest = [], []
        for unit in units:
            selected = {test.id().startswith("test_audit.ScannerRegressionTest.") for test in unit}
            if len(selected) != 1:
                raise RuntimeError("Scanner tests share setup with the remaining suite")
            (fixtures if True in selected else rest).append(unit)
        expected_ids = sorted(test.id() for unit in fixtures for test in unit)
        if not expected_ids:
            raise RuntimeError("No scanner fixtures discovered")
        # A fresh directory is created exclusively by ci_overlap for this job.
        inventory = Path(os.environ["RUNNER_TEMP"]) / "ci-fixtures" / "results.json"
        if args.scanner_fixtures:
            units = fixtures
            tests = [test for unit in fixtures for test in unit]
        else:
            if (inventory.parent / "status").read_text() != "0":
                raise RuntimeError("Scanner fixture phase did not succeed")
            receipt = json.loads(inventory.read_text())
            earlier = receipt["ids"]
            prior_skips = receipt["skipped"]
            prior_expected = receipt["expected_failures"]
            if (
                any(type(n) is not int or n < 0 for n in (prior_skips, prior_expected))
                or prior_skips + prior_expected > len(expected_ids)
            ):
                raise RuntimeError("Invalid scanner outcome counts")
            if earlier != expected_ids:
                raise RuntimeError("Scanner results disagree with full discovery")
            units = rest

    if not args.scanner_fixtures and args.ci_shard != "research" and not prepare_lean():
        return 1

    with tempfile.TemporaryDirectory(prefix="run-tests-") as folder:
        ran, skipped, expected_failures, problems = run(units, args.workers, args.timeout, Path(folder))
    ran.extend(earlier)
    skipped += prior_skips
    expected_failures += prior_expected

    if args.verbose:
        print("\n".join(sorted(ran)))
    expected, actual = Counter(test.id() for test in tests), Counter(ran)
    for label, difference in (("did not run", expected - actual), ("ran unexpectedly", actual - expected)):
        for name in sorted(difference.elements()):
            print(f"{label}: {name}")

    print(f"{'-' * 70}\nRan {len(ran)} of {len(tests)} tests in {time.monotonic() - started:.3f}s")
    counts = Counter(kind for kind, _, _ in problems)
    if skipped:
        counts["skipped"] = skipped
    if expected_failures:
        counts["expected failures"] = expected_failures
    detail = ", ".join(f"{kind.lower()}={count}" for kind, count in counts.items())
    failed = bool(problems) or expected != actual
    print(("FAILED" if failed else "OK") + (f" ({detail})" if detail else ""))
    if args.scanner_fixtures and not failed:
        with inventory.open("x") as output:
            json.dump({
                "ids": sorted(ran), "skipped": skipped, "expected_failures": expected_failures,
            }, output)
    if args.ci_shard and not failed:
        path = Path(os.environ["RUNNER_TEMP"]) / f"{args.ci_shard}-plan.sha256"
        with path.open("x") as output:
            print(digest, file=output)
    return int(failed)


def prepare_lean():
    try:
        from verification.check import prepare_scores_for_fork
        from verification.source import extractor

        # These strict builds use distinct temporary directories. Join the worker
        # before forking so children inherit both results and no active threads.
        build_start = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            scores = pool.submit(prepare_scores_for_fork)
            extractor()
            scores.result()
        print(f"Lean test builds finished in {time.monotonic() - build_start:.3f}s", flush=True)
    except Exception:
        traceback.print_exc()
        print("FAILED (the Lean extractor or score module did not build)")
        return False

    return True


if __name__ == "__main__":
    sys.exit(main())
