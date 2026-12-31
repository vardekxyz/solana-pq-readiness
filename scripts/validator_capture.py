#!/usr/bin/env python3
"""Validate and compare anonymous Validator Storage Capture Protocol v1 files."""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    from scripts import validator_io
except ModuleNotFoundError:  # Direct invocation keeps only scripts/ on sys.path.
    import validator_io

REVISION = re.compile(r"(?:[a-f0-9]{40}|v?\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?)")
KIND = "solpq-validator-storage-capture"
WORKLOADS = {"baseline", "replay", "catchup", "snapshot-restore", "controlled-stress"}
TOPOLOGIES = {"dedicated-block-device", "shared-logical-volume"}
CAPTURE_KEYS = {
    "schemaVersion",
    "kind",
    "evidence",
    "operatorAttestation",
    "client",
    "os",
    "storageTopology",
    "sampling",
    "workload",
    "slotStart",
    "slotEnd",
    "report",
}
REPORT_KEYS = {
    "schemaVersion",
    "kind",
    "source",
    "startUtc",
    "endUtc",
    "durationSeconds",
    "intervals",
    "latencyScope",
    "physicality",
    "devices",
    "metrics",
}
CLIENT_KEYS = {"name", "build"}
OS_KEYS = {"family", "kernel"}
SAMPLING_KEYS = {"intervalSeconds", "samples"}
ADAPTER_KEYS = {"id", "revision"}
METRIC_KEYS = set(validator_io.fixture()["metrics"])
DEVICE_KEYS = set(validator_io.fixture()["devices"][0])
CORE_DEVICE_FIELDS = {
    "readMBps",
    "writeMBps",
    "readIops",
    "writeIops",
    "writeBytes",
    "queueDepth",
    "busyPct",
    "peakWriteMBps",
}


def fail(message: str) -> None:
    raise ValueError(message)


def number(value: Any, label: str, *, integer: bool = False) -> float | int:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
    ):
        fail(f"{label} must be a non-negative finite number")
    if integer and (not isinstance(value, int) or value < 0):
        fail(f"{label} must be a non-negative integer")
    return value


def object_keys(
    value: Any, expected: set[str], label: str, *, optional: set[str] | None = None
) -> dict[str, Any]:
    optional = optional or set()
    allowed = expected.union(optional)
    if (
        not isinstance(value, dict)
        or set(value).difference(allowed)
        or not expected.issubset(value)
    ):
        fail(f"invalid {label} fields")
    return value


def text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128:
        fail(f"invalid {label}")
    return value


def timestamp(value: Any, label: str) -> datetime:
    value = text(value, label)
    if not value.endswith("Z"):
        fail(f"{label} must be UTC")
    try:
        return datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"invalid {label}") from error


def validate_report(report: Any, evidence: str) -> dict[str, Any]:
    report = object_keys(report, REPORT_KEYS, "report")
    if report.get("schemaVersion") != 1 or report.get("kind") != "solpq-validator-io":
        fail("unsupported report")
    if (
        report.get("source") not in {"linux", "fixture"}
        or report.get("physicality") != "block-device"
    ):
        fail("invalid report scope")
    if (evidence == "synthetic") != (report["source"] == "fixture"):
        fail("evidence and report source disagree")
    start, end = (
        timestamp(report.get("startUtc"), "report startUtc"),
        timestamp(report.get("endUtc"), "report endUtc"),
    )
    if end <= start:
        fail("report UTC boundaries are invalid")
    duration = number(report.get("durationSeconds"), "report durationSeconds")
    if duration <= 0:
        fail("duration must be positive")
    intervals = number(report.get("intervals"), "report intervals", integer=True)
    utc_duration = (end - start).total_seconds()
    if abs(duration - utc_duration) > max(0.01, utc_duration * 0.01):
        fail("report duration and UTC boundaries disagree")
    if not isinstance(report.get("latencyScope"), str) or intervals < 1:
        fail("invalid report sampling")
    devices = report.get("devices")
    if not isinstance(devices, list) or not devices or len(devices) > 4:
        fail("invalid report devices")
    roles: set[str] = set()
    for device in devices:
        object_keys(device, DEVICE_KEYS, "device")
        role = device.get("role")
        if role not in validator_io.ROLES or role in roles:
            fail("invalid report device roles")
        roles.add(role)
        for key, value in device.items():
            if key == "role":
                continue
            if key in CORE_DEVICE_FIELDS and value is None:
                fail("missing core device " + key)
            if value is not None:
                number(value, "device " + key)
        if device["busyPct"] > 100 or device["peakWriteMBps"] < device["writeMBps"]:
            fail("invalid device utilization or peak rate")
        expected = device["writeBytes"] / duration / 1_000_000
        if abs(expected - device["writeMBps"]) > max(0.000001, expected * 0.00001):
            fail("device write bytes and rate disagree")
    metrics = object_keys(report.get("metrics"), METRIC_KEYS, "metrics")
    for key, value in metrics.items():
        if value is not None:
            number(value, "metric " + key)
    return report


def validate_capture(raw: Any) -> dict[str, Any]:
    capture = object_keys(raw, CAPTURE_KEYS, "capture", optional={"adapter"})
    if capture.get("schemaVersion") != 1 or capture.get("kind") != KIND:
        fail("unsupported capture")
    evidence = capture.get("evidence")
    if (
        evidence not in {"synthetic", "measured"}
        or capture.get("operatorAttestation") is not True
    ):
        fail("invalid evidence or operator attestation")
    client = object_keys(capture.get("client"), CLIENT_KEYS, "client")
    os_info = object_keys(capture.get("os"), OS_KEYS, "os")
    for label, obj in (("client", client), ("os", os_info)):
        for key, value in obj.items():
            text(value, label + " " + key)
    report = validate_report(capture.get("report"), evidence)
    report_roles = {device["role"] for device in report["devices"]}
    topology = capture.get("storageTopology")
    if not isinstance(topology, dict) or set(topology) != report_roles:
        fail("storage topology must match report device roles")
    if any(not isinstance(v, str) or v not in TOPOLOGIES for v in topology.values()):
        fail("invalid storage topology")
    if any(
        role != "shared" and v != "dedicated-block-device"
        for role, v in topology.items()
    ):
        fail("shared drives must use the shared role")
    if topology.get("shared") == "dedicated-block-device":
        fail("shared device cannot be marked dedicated")
    sampling = object_keys(capture.get("sampling"), SAMPLING_KEYS, "sampling")
    interval_seconds = number(
        sampling.get("intervalSeconds"), "sampling intervalSeconds"
    )
    samples = number(sampling.get("samples"), "sampling samples", integer=True)
    if interval_seconds <= 0 or samples < 2:
        fail("invalid sampling")
    if capture.get("workload") not in WORKLOADS:
        fail("invalid workload")
    start, end = (
        number(capture.get("slotStart"), "slotStart", integer=True),
        number(capture.get("slotEnd"), "slotEnd", integer=True),
    )
    if end <= start:
        fail("invalid slot boundaries")
    adapter = capture.get("adapter")
    if adapter is not None:
        adapter = object_keys(adapter, ADAPTER_KEYS, "adapter")
        for key, value in adapter.items():
            text(value, "adapter " + key)
    if report["intervals"] != samples - 1:
        fail("sampling samples and report intervals disagree")
    expected_duration = interval_seconds * report["intervals"]
    if abs(report["durationSeconds"] - expected_duration) > max(
        0.01, expected_duration * 0.01
    ):
        fail("sampling protocol and report duration disagree")
    if evidence == "measured":
        if os_info["family"] != "Linux" or not REVISION.fullmatch(client["build"]):
            fail("measured capture requires Linux and a versioned client build")
        if adapter and not REVISION.fullmatch(adapter["revision"]):
            fail("provide a release or commit for the adapter")
        histograms = any(
            d[k] is not None
            for d in report["devices"]
            for k in ("p95OperationWriteMs", "p99OperationWriteMs")
        )
        if (
            histograms or any(v is not None for v in report["metrics"].values())
        ) and not adapter:
            fail("measured metrics require a versioned adapter")
    if capture["workload"] == "baseline" and report["metrics"][
        "catchupSeconds"
    ] not in (None, 0):
        fail("baseline cannot report catch-up")
    return capture


def compatible(baseline: dict[str, Any], comparison: dict[str, Any]) -> None:
    if baseline["workload"] != "baseline" or comparison["workload"] == "baseline":
        fail("comparison requires a baseline and a named comparison workload")
    baseline_roles = {item["role"] for item in baseline["report"]["devices"]}
    comparison_roles = {item["role"] for item in comparison["report"]["devices"]}
    if baseline_roles != comparison_roles:
        fail("captures use incompatible device roles")
    for key in ("evidence", "client", "os", "storageTopology", "sampling", "adapter"):
        if baseline.get(key) != comparison.get(key):
            fail("captures use incompatible " + key)
    base_end = timestamp(baseline["report"]["endUtc"], "baseline endUtc")
    compared_start = timestamp(comparison["report"]["startUtc"], "comparison startUtc")
    if compared_start < base_end:
        fail("capture time ranges overlap")
    if comparison["slotStart"] < baseline["slotEnd"]:
        fail("capture slot ranges overlap")


def compare(baseline: dict[str, Any], comparison: dict[str, Any]) -> dict[str, Any]:
    baseline, comparison = validate_capture(baseline), validate_capture(comparison)
    compatible(baseline, comparison)

    def device_rates(capture: dict[str, Any]) -> dict[str, float]:
        return {
            device["role"]: device["writeMBps"]
            for device in capture["report"]["devices"]
        }

    before, after = device_rates(baseline), device_rates(comparison)
    metrics = {}
    for key in (
        "bytesPerSlot",
        "writeAmplification",
        "slotsPerSecond",
        "queueDepth",
        "busyPct",
        "slotLag",
        "compactionAmplification",
    ):
        one = baseline["report"]["metrics"].get(key)
        two = comparison["report"]["metrics"].get(key)
        if key in {"queueDepth", "busyPct"}:
            one = next(
                (
                    d[key]
                    for d in baseline["report"]["devices"]
                    if d["role"] == "ledger"
                ),
                None,
            )
            two = next(
                (
                    d[key]
                    for d in comparison["report"]["devices"]
                    if d["role"] == "ledger"
                ),
                None,
            )
        metrics[key] = None if one is None or two is None else round(two - one, 6)
    return {
        "schemaVersion": 1,
        "kind": "solpq-validator-storage-comparison",
        "evidence": baseline["evidence"],
        "workload": comparison["workload"],
        "deviceWriteMBpsDelta": {
            role: round(after[role] - before[role], 6) for role in sorted(before)
        },
        "metricDelta": metrics,
        "limitations": "Block-device aggregates only. They do not establish controller or NAND writes, validator attribution, or physical storage demand.",
    }


def fixture_pair() -> tuple[dict[str, Any], dict[str, Any]]:
    report = validator_io.fixture()

    def capture(
        workload: str, report_start: str, report_end: str, slot_start: int
    ) -> dict[str, Any]:
        current = copy.deepcopy(report)
        current["startUtc"], current["endUtc"] = report_start, report_end
        if workload != "baseline":
            current["devices"][0]["writeMBps"] *= 2
            current["devices"][0]["writeBytes"] *= 2
            current["devices"][0]["peakWriteMBps"] *= 2
            current["metrics"]["bytesPerSlot"] *= 2
        return {
            "schemaVersion": 1,
            "kind": KIND,
            "evidence": "synthetic",
            "operatorAttestation": True,
            "client": {"name": "agave", "build": "fixture-v1"},
            "os": {"family": "Linux", "kernel": "fixture"},
            "storageTopology": {"ledger": "dedicated-block-device"},
            "sampling": {"intervalSeconds": 5, "samples": 3},
            "workload": workload,
            "slotStart": slot_start,
            "slotEnd": slot_start + 10,
            "report": current,
            "adapter": {"id": "fixture", "revision": "1"},
        }

    return capture(
        "baseline", "2026-12-27T00:00:00Z", "2026-12-27T00:00:10Z", 100
    ), capture("replay", "2026-12-27T00:01:00Z", "2026-12-27T00:01:10Z", 110)


def load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError("unable to read capture") from error


def create(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Build one private manifest from a collector report."
    )
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--workload", choices=sorted(WORKLOADS), required=True)
    parser.add_argument("--slot-start", type=int, required=True)
    parser.add_argument(
        "--slot-end", type=int, required=True, help="Exclusive upper bound"
    )
    parser.add_argument(
        "--attest",
        action="store_true",
        required=True,
        help="Confirm the hardware, configuration and capture details are accurate",
    )
    parser.add_argument(
        "--output", type=Path, required=True, help="New local file, never overwritten"
    )
    args = parser.parse_args(argv)
    profile = object_keys(
        load(args.metadata),
        {"schemaVersion", "client", "os", "storageTopology", "sampling"},
        "metadata",
        optional={"adapter"},
    )
    report = object_keys(load(args.report), REPORT_KEYS, "report")
    capture = validate_capture(
        {
            **profile,
            "kind": KIND,
            "operatorAttestation": args.attest,
            "workload": args.workload,
            "slotStart": args.slot_start,
            "slotEnd": args.slot_end,
            "evidence": "synthetic" if report["source"] == "fixture" else "measured",
            "report": report,
        }
    )
    # Link only a complete private file. A concurrent creator wins without data loss.
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=args.output.parent
        ) as temp:
            json.dump(capture, temp, allow_nan=False, sort_keys=True, indent=2)
            temp.write("\n")
            temp.flush()
            os.link(temp.name, args.output)
    except FileExistsError:
        fail("output already exists, choose a new file")
    except OSError:
        fail("unable to create private output")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(
        description=__doc__, epilog="Run with create --help to prepare one capture."
    )
    parser.add_argument("baseline", type=Path, nargs="?")
    parser.add_argument("comparison", type=Path, nargs="?")
    parser.add_argument("--fixture", action="store_true")
    try:
        if argv[:1] == ["create"]:
            return create(argv[1:])
        args = parser.parse_args(argv)
        if args.fixture:
            if args.baseline or args.comparison:
                fail("--fixture does not accept capture paths")
            output = compare(*fixture_pair())
        elif args.baseline and args.comparison:
            output = compare(load(args.baseline), load(args.comparison))
        else:
            fail("supply baseline and comparison capture paths")
        json.dump(output, sys.stdout, sort_keys=True, separators=(",", ":"))
        sys.stdout.write("\n")
        return 0
    except (TypeError, OverflowError, RecursionError):
        print("validator_capture: invalid field type or size", file=sys.stderr)
        return 2
    except ValueError as error:
        print("validator_capture: " + str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
