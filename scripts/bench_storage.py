#!/usr/bin/env python3
"""Run bounded fio storage measurements for a dedicated validator scratch mount.

This program never formats, mounts, discovers, or names a block device.  Its caller
must select and validate a dedicated mounted directory.  fio receives one fresh,
private regular file at a time and its output is reduced to portable aggregates.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

FIO = Path("/usr/bin/fio")
SMOKE_BYTES = 64 * 1024 * 1024
FULL_BYTES = 512 * 1024 * 1024
SMOKE_RECORDS = 2_048
FULL_RECORDS = 16_384
FIO_VERSION = re.compile(r"fio-[0-9]+(?:[.][0-9]+){1,2}")


def fail(message: str) -> None:
    raise ValueError(message)


def _integer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        fail(f"fio reported an invalid {label}")
    return int(value)


def preflight(mount: Path, full: bool) -> dict[str, Any]:
    """Check only local prerequisites.  It intentionally does not probe devices."""
    if not mount.is_dir():
        fail("scratch mount must be an existing directory")
    if not os.access(mount, os.W_OK | os.X_OK):
        fail("scratch mount is not writable")
    if not FIO.is_file() or not os.access(FIO, os.X_OK):
        fail("fio must be installed at /usr/bin/fio")
    try:
        version = subprocess.run(
            [str(FIO), "--version"],
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        fail("could not run fio")
    if not FIO_VERSION.fullmatch(version):
        fail("fio returned an unsupported version")
    required = (FULL_BYTES if full else SMOKE_BYTES) * 2
    free = shutil.disk_usage(mount).free
    if free < required:
        fail(f"scratch mount needs at least {required} free bytes")
    return {"fio": version, "freeBytes": free, "requiredBytes": required}


def _percentile(job: dict[str, Any], key: str) -> dict[str, int]:
    latency = job.get(key, {})
    values = latency.get("percentile", {}) if isinstance(latency, dict) else {}
    if not isinstance(values, dict):
        fail("fio returned no latency percentiles")
    if "95.000000" not in values or "99.000000" not in values:
        fail("fio returned incomplete latency percentiles")
    return {
        "p95Ns": _integer(values["95.000000"], "p95 latency"),
        "p99Ns": _integer(values["99.000000"], "p99 latency"),
    }


def _summary(profile: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    jobs = payload.get("jobs")
    if not isinstance(jobs, list) or len(jobs) != 1 or not isinstance(jobs[0], dict):
        fail("fio returned no single-job result")
    job = jobs[0]
    if _integer(job.get("error"), "job error") != 0:
        fail("fio reported a job error")
    direction = "read" if profile["rw"] in {"read", "randread"} else "write"
    stats = job.get(direction)
    if not isinstance(stats, dict):
        fail("fio returned no direction result")
    latency_key = "clat_ns" if isinstance(stats.get("clat_ns"), dict) else "lat_ns"
    io_bytes = _integer(stats.get("io_bytes"), "byte count")
    if io_bytes != profile["io"]:
        fail("fio completed a short I/O workload")
    return {
        "name": profile["name"],
        "mode": profile["rw"],
        "blockSize": profile["bs"],
        "bytes": io_bytes,
        "iops": _integer(stats.get("iops"), "iops"),
        "bandwidthBytesPerSec": _integer(stats.get("bw_bytes"), "bandwidth"),
        **_percentile(stats, latency_key),
    }


def _profiles(full: bool) -> list[dict[str, Any]]:
    size = FULL_BYTES if full else SMOKE_BYTES
    records = FULL_RECORDS if full else SMOKE_RECORDS
    return [
        {"name": "sequential-write-1m", "rw": "write", "bs": 1024 * 1024, "io": size},
        {"name": "sequential-read-1m", "rw": "read", "bs": 1024 * 1024, "io": size},
        {"name": "random-write-4k", "rw": "randwrite", "bs": 4096, "io": size},
        {"name": "random-read-4k", "rw": "randread", "bs": 4096, "io": size},
        {"name": "pq-record-write-8k", "rw": "write", "bs": 8192, "io": records * 8192},
        {
            "name": "pq-record-write-12k",
            "rw": "write",
            "bs": 12288,
            "io": records * 12288,
        },
    ]


def _run(profile: dict[str, Any], work: Path) -> dict[str, Any]:
    command = [
        str(FIO),
        "--output-format=json",
        "--name=" + profile["name"],
        "--filename=payload.bin",
        "--rw=" + profile["rw"],
        "--bs=" + str(profile["bs"]),
        "--size=" + str(profile["io"]),
        "--io_size=" + str(profile["io"]),
        "--ioengine=psync",
        "--numjobs=1",
        "--direct=1",
        "--group_reporting",
        "--thread=1",
        "--randrepeat=1",
        "--invalidate=1",
        "--percentile_list=95:99",
    ]
    try:
        completed = subprocess.run(
            command, cwd=work, text=True, capture_output=True, timeout=300, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        fail(f"fio {profile['name']} did not finish")
    if completed.returncode:
        fail(f"fio {profile['name']} failed")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        fail(f"fio {profile['name']} returned invalid JSON: {error}")


def run(mount: Path, full: bool) -> dict[str, Any]:
    """Measure profiles in an automatically removed private directory on ``mount``."""
    ready = preflight(mount, full)
    measurements = []
    with tempfile.TemporaryDirectory(prefix="solpq-storage-", dir=mount) as work:
        os.chmod(work, 0o700)
        profiles = _profiles(full)
        baseline, pq = profiles[:-2], profiles[-2:]
        for repeat in range(3 if full else 1):
            ordered = baseline + (pq if repeat % 2 == 0 else list(reversed(pq)))
            for profile in ordered:
                result = _summary(profile, _run(profile, Path(work)))
                result["repeat"] = repeat + 1
                measurements.append(result)
    return {
        "kind": "solpq-storage-benchmark",
        "schemaVersion": 1,
        "mode": "full" if full else "smoke",
        "fio": ready["fio"],
        "measurements": measurements,
    }
