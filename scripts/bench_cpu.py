#!/usr/bin/env python3
"""Run the existing pinned Agave PQ benchmark and return an anonymous summary.

This adapter deliberately delegates benchmark construction to ``bench/run.py``.
It limits Cargo to one job, uses a unique temporary result name, and removes only
that result after extracting the figures needed by Infrastructure Lab.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
RUNNER = BENCH / "run.py"
TOOLCHAIN = BENCH / "rust-toolchain.toml"
DEFAULT_TIMEOUT_SECONDS = 5_400
MIN_FREE_BYTES = 5 * 1024**3


def fail(message: str) -> None:
    raise ValueError(message)


def finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        fail(f"invalid {label}")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        fail(f"invalid {label}")
    return result


def preflight() -> dict[str, str]:
    """Check only local requirements. This does not fetch, build, or benchmark."""
    if not RUNNER.is_file() or not TOOLCHAIN.is_file():
        fail("the pinned Agave benchmark is unavailable")
    tools = {
        name: shutil.which(name)
        for name in (
            "git",
            "cargo",
            "rustc",
            "rustup",
            "cc",
            "clang",
            "cmake",
            "perl",
            "pkg-config",
            "protoc",
        )
    }
    missing = sorted(name for name, path in tools.items() if not path)
    if missing:
        fail(f"missing benchmark tools: {', '.join(missing)}")
    channel_match = re.search(
        r'^channel\s*=\s*"([^"]+)"\s*$', TOOLCHAIN.read_text(), re.MULTILINE
    )
    if not channel_match:
        fail("invalid pinned Rust toolchain")
    pinned = channel_match.group(1)
    installed = subprocess.run(
        ["rustup", "toolchain", "list"], check=True, capture_output=True, text=True
    ).stdout.splitlines()
    if not any(
        line.split()
        and line.split()[0]
        in {pinned, f"{pinned}-{os.uname().machine}-unknown-linux-gnu"}
        for line in installed
    ):
        fail(f"pinned Rust toolchain is not installed: {pinned}")
    checkout = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--is-inside-work-tree"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if checkout != "true":
        fail("benchmark must run from a Git checkout")
    if shutil.disk_usage(BENCH).free < MIN_FREE_BYTES:
        fail("at least 5 GiB of free space is required for the pinned Agave build")
    return {"benchmark": "agave-pq", "toolchain": pinned}


def summary(result: dict[str, Any]) -> dict[str, Any]:
    """Extract public numeric figures without retaining machine or path metadata."""
    if result.get("part") != "speed" or result.get("idle") is not True:
        fail("benchmark result is not an idle speed run")
    commit = result.get("agave", {}).get("commit")
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        fail("benchmark result has no Agave commit")
    runs = result.get("runs")
    if isinstance(runs, bool) or not isinstance(runs, int) or runs < 1:
        fail("invalid benchmark run count")
    machine = result.get("machine")
    if not isinstance(machine, dict) or not isinstance(
        machine.get("virtual_machine"), bool
    ):
        fail("invalid virtual-machine indicator")
    physical_cores = machine.get("physical_cores")
    if (
        isinstance(physical_cores, bool)
        or not isinstance(physical_cores, int)
        or physical_cores < 1
    ):
        fail("invalid physical core count")

    verification: dict[str, list[dict[str, Any]]] = {"mldsa44": [], "ed25519": []}
    for row in result.get("verify", {}).get("rows", []):
        scheme = row.get("scheme")
        if scheme in {"ML-DSA-44", "Ed25519"} and row.get("path") == "Agave":
            threads = row.get("threads")
            if not isinstance(threads, int) or threads < 1:
                fail("invalid verification thread count")
            key = "mldsa44" if scheme == "ML-DSA-44" else "ed25519"
            verification[key].append(
                {
                    "threads": threads,
                    "transactionsPerSecond": finite_number(
                        row.get("per_second", {}).get("median"),
                        "verification throughput",
                    ),
                }
            )
    if not verification["mldsa44"]:
        fail("benchmark result has no Agave ML-DSA-44 throughput")
    if not verification["ed25519"]:
        fail("benchmark result has no Agave Ed25519 throughput")
    shreds = []
    for row in result.get("shred", []):
        mib = row.get("mib")
        if not isinstance(mib, int) or mib < 1:
            fail("invalid shred workload size")
        shreds.append(
            {
                "mib": mib,
                "milliseconds": finite_number(
                    row.get("ms", {}).get("median"), "shred duration"
                ),
                "dataShreds": row.get("data_shreds"),
            }
        )
    if not shreds or any(
        not isinstance(row["dataShreds"], int) or row["dataShreds"] < 1
        for row in shreds
    ):
        fail("benchmark result has no valid shred timings")
    return {
        "schemaVersion": 1,
        "benchmark": "agave-pq",
        "agaveCommit": commit,
        "runs": runs,
        "virtualMachine": machine["virtual_machine"],
        "physicalCores": physical_cores,
        "verification": verification,
        "shredding": shreds,
    }


def stop(process: subprocess.Popen[str]) -> None:
    """Stop only the process group created for this invocation."""
    if process.poll() is not None:
        return
    os.killpg(process.pid, signal.SIGTERM)
    try:
        process.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()


def run(timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Run one bounded, one-job benchmark and return its sanitized summary."""
    if (
        not isinstance(timeout_seconds, int)
        or not 1 <= timeout_seconds <= DEFAULT_TIMEOUT_SECONDS
    ):
        fail("timeout must be between 1 and 5400 seconds")
    preflight()
    name = f"infra-{uuid.uuid4().hex}"
    result_path = BENCH / "results" / f"{name}.json"
    if result_path.exists():
        fail("refusing to overwrite an existing benchmark result")
    environment = dict(os.environ)
    environment["CARGO_BUILD_JOBS"] = "1"
    process = subprocess.Popen(
        [sys.executable, str(RUNNER), name],
        cwd=BENCH,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        try:
            process.communicate(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            stop(process)
            fail("Agave benchmark exceeded its timeout")
        except KeyboardInterrupt:
            stop(process)
            raise
        if process.returncode:
            fail(f"Agave benchmark failed with exit status {process.returncode}")
        try:
            return summary(json.loads(result_path.read_text()))
        except (OSError, json.JSONDecodeError) as error:
            fail(f"invalid benchmark result: {error}")
    finally:
        result_path.unlink(missing_ok=True)
