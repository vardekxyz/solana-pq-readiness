#!/usr/bin/env python3
"""Collect anonymous Linux block-device counters for SolPQ Infrastructure Lab.

This program reads kernel counters only. It never opens a validator RPC endpoint,
discovers mounts, or exports device names. See docs/validator-io.md.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROLES = {"ledger", "accounts", "snapshots", "shared"}
SECTOR_BYTES = 512
COUNTERS = (
    "logicalLedgerBytes",
    "ingestedBytes",
    "processedSlots",
    "replaySlot",
    "clusterSlot",
    "accountsCreated",
    "accountsRead",
    "accountsWritten",
    "compactionReadBytes",
    "compactionWriteBytes",
    "stallSeconds",
    "snapshotCreateSeconds",
    "snapshotRestoreSeconds",
    "catchupSeconds",
)
CUMULATIVE_FIELDS = (0, 1, 2, 3, 4, 5, 6, 7, 9, 10)


def fail(message: str) -> None:
    raise ValueError(message)


def parse_device(value: str) -> tuple[str, str]:
    try:
        role, name = value.split("=", 1)
    except ValueError:
        fail("--device must use role=device")
    if role not in ROLES or not name or "/" in name or name in {".", ".."}:
        fail("invalid device role or name")
    return role, name


def read_stat(name: str) -> list[int]:
    path = Path("/sys/block") / name / "stat"
    try:
        fields = [int(value) for value in path.read_text().split()]
    except (OSError, ValueError) as error:
        fail(f"unable to read Linux block counters for requested device: {error}")
    if len(fields) < 11 or any(value < 0 for value in fields):
        fail("invalid Linux block counter record")
    return fields


def parent_device(name: str) -> str | None:
    """Return a partition's parent block device when sysfs exposes one."""
    path = Path("/sys/class/block") / name
    if not (path / "partition").exists():
        return None
    try:
        return path.resolve().parent.name
    except OSError:
        fail("unable to resolve requested block-device topology")


def validate_topology(names: tuple[str, ...]) -> None:
    parents = {name: parent_device(name) for name in names}
    for parent in parents.values():
        if parent in names:
            fail("parent device and its partition cannot be captured together")


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, math.ceil(len(ordered) * q) - 1)], 3)


def number(value: Any, label: str) -> float:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(value)
        or value < 0
    ):
        fail(f"metrics {label} must be a non-negative finite number")
    return float(value)


def parse_utc(value: Any) -> datetime:
    if not isinstance(value, str):
        fail("metrics capturedAt must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        fail("metrics capturedAt must be an ISO-8601 timestamp")
    if parsed.tzinfo is None:
        fail("metrics capturedAt must include a UTC offset")
    return parsed.astimezone(UTC)


def read_sidecar(path: str, expected_at: datetime, tolerance: float) -> dict[str, Any]:
    """Read an atomically replaced current-counter document near a sample boundary."""
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as error:
        fail(f"unable to read metrics sidecar: {error}")
    if not isinstance(raw, dict):
        fail("metrics sidecar must be an object")
    captured = parse_utc(raw.get("capturedAt"))
    if (captured - expected_at).total_seconds() > tolerance or (
        expected_at - captured
    ).total_seconds() > tolerance:
        fail("metrics sidecar timestamp is not aligned with the capture boundary")
    counters = {key: number(raw[key], key) for key in COUNTERS if key in raw}
    histograms = raw.get("writeLatencyHistogramMs", {})
    if not isinstance(histograms, dict):
        fail("writeLatencyHistogramMs must be an object when supplied")
    if histograms and raw.get("histogramFormat") != "disjoint":
        fail("writeLatencyHistogramMs requires histogramFormat=disjoint")
    parsed_histograms: dict[str, dict[float, float]] = {}
    for name, histogram in histograms.items():
        if not isinstance(name, str) or not isinstance(histogram, dict):
            fail("write latency histogram must map device names to bucket objects")
        buckets: dict[float, float] = {}
        for boundary, count in histogram.items():
            try:
                boundary_value = float(boundary)
            except (TypeError, ValueError):
                fail("write latency histogram boundaries must be positive milliseconds")
            if not math.isfinite(boundary_value) or boundary_value <= 0:
                fail("write latency histogram boundaries must be positive milliseconds")
            if boundary_value in buckets or type(count) is not int:
                fail("histogram buckets must be distinct with integer counts")
            buckets[boundary_value] = number(count, "writeLatencyHistogramMs")
        parsed_histograms[name] = buckets
    return {
        "capturedAt": captured,
        "counters": counters,
        "histograms": parsed_histograms,
    }


def metric_deltas(
    start: dict[str, Any] | None, end: dict[str, Any] | None
) -> tuple[dict[str, float | None], dict[str, dict[float, float]]]:
    values = {key: None for key in COUNTERS}
    histogram_deltas: dict[str, dict[float, float]] = {}
    if start is None or end is None:
        return values, histogram_deltas
    if start["capturedAt"] >= end["capturedAt"]:
        fail("metrics sidecar timestamp did not increase during capture")
    for key in COUNTERS:
        present = key in start["counters"] or key in end["counters"]
        if present:
            if key not in start["counters"] or key not in end["counters"]:
                fail(f"metrics {key} must appear in both boundary snapshots")
            if key in {"replaySlot", "clusterSlot"}:
                values[key] = end["counters"][key]
                continue
            delta = end["counters"][key] - start["counters"][key]
            if delta < 0:
                fail(f"metrics {key} decreased during the interval")
            values[key] = delta
    for name in set(start["histograms"]) | set(end["histograms"]):
        first, last = start["histograms"].get(name), end["histograms"].get(name)
        if first is None or last is None or set(first) != set(last):
            fail("write latency histogram buckets must match at both boundaries")
        delta = {bucket: last[bucket] - first[bucket] for bucket in first}
        if any(value < 0 for value in delta.values()):
            fail("write latency histogram decreased during the interval")
        histogram_deltas[name] = delta
    return values, histogram_deltas


def histogram_percentile(
    histogram: dict[float, float], quantile: float
) -> float | None:
    total = sum(histogram.values())
    if not total:
        return None
    target, running = total * quantile, 0.0
    for boundary, count in sorted(histogram.items()):
        running += count
        if running >= target:
            return boundary
    return None


def aggregate(
    samples: list[tuple[float, list[list[int]]]],
    roles: list[str],
    duration: float,
    source: str,
    metric_values: dict[str, float | None],
    histogram_deltas: dict[str, dict[float, float]] | None = None,
    device_names: list[str] | None = None,
    start_utc: datetime | None = None,
    end_utc: datetime | None = None,
) -> dict[str, Any]:
    if len(samples) < 2 or duration <= 0:
        fail("at least two samples over positive elapsed time are required")
    devices: list[dict[str, Any]] = []
    histogram_deltas = histogram_deltas or {}
    device_names = device_names or roles
    ledger_write_bytes: float | None = None
    for index, role in enumerate(roles):
        intervals: list[dict[str, float]] = []
        for (before_time, before), (after_time, after) in itertools.pairwise(samples):
            interval_duration = after_time - before_time
            if interval_duration <= 0:
                fail("monotonic samples must be strictly increasing")
            delta = [after[index][field] - before[index][field] for field in range(11)]
            # Field 8 is the instantaneous in-flight count. It is not a counter.
            if any(delta[field] < 0 for field in CUMULATIVE_FIELDS):
                fail("block counter reset or device replacement detected")
            intervals.append(
                {
                    "duration": interval_duration,
                    "read_ops": delta[0],
                    "read_bytes": delta[2] * SECTOR_BYTES,
                    "read_ms": delta[3],
                    "write_ops": delta[4],
                    "write_bytes": delta[6] * SECTOR_BYTES,
                    "write_ms": delta[7],
                    "io_ms": delta[9],
                    "weighted_ms": delta[10],
                }
            )
        totals = {
            key: sum(item[key] for item in intervals)
            for key in intervals[0]
            if key != "duration"
        }
        read_means = [
            item["read_ms"] / item["read_ops"] for item in intervals if item["read_ops"]
        ]
        service_means = [
            item["write_ms"] / item["write_ops"]
            for item in intervals
            if item["write_ops"]
        ]
        histogram = histogram_deltas.get(device_names[index], {})
        operation_p95 = histogram_percentile(histogram, 0.95)
        operation_p99 = histogram_percentile(histogram, 0.99)
        if role == "ledger":
            ledger_write_bytes = totals["write_bytes"]
        devices.append(
            {
                "role": role,
                "readMBps": round(totals["read_bytes"] / duration / 1_000_000, 6),
                "writeMBps": round(totals["write_bytes"] / duration / 1_000_000, 6),
                "readIops": round(totals["read_ops"] / duration, 6),
                "writeIops": round(totals["write_ops"] / duration, 6),
                "writeBytes": int(totals["write_bytes"]),
                "queueDepth": round(totals["weighted_ms"] / (duration * 1000), 6),
                "busyPct": round(min(100.0, totals["io_ms"] / (duration * 10)), 6),
                "p95ReadMs": percentile(read_means, 0.95),
                "p99ReadMs": percentile(read_means, 0.99),
                "p95WriteMs": percentile(service_means, 0.95),
                "p99WriteMs": percentile(service_means, 0.99),
                "p95OperationWriteMs": operation_p95,
                "p99OperationWriteMs": operation_p99,
                "peakWriteMBps": round(
                    max(item["write_bytes"] / item["duration"] for item in intervals)
                    / 1_000_000,
                    6,
                ),
            }
        )
    processed = metric_values["processedSlots"]
    logical = metric_values["logicalLedgerBytes"]
    ingested = metric_values["ingestedBytes"]
    comp_write = metric_values["compactionWriteBytes"]
    lag = None
    if (
        metric_values["clusterSlot"] is not None
        and metric_values["replaySlot"] is not None
    ):
        candidate_lag = metric_values["clusterSlot"] - metric_values["replaySlot"]
        lag = candidate_lag if candidate_lag >= 0 else None
    return {
        "schemaVersion": 1,
        "kind": "solpq-validator-io",
        "source": source,
        "startUtc": start_utc.isoformat().replace("+00:00", "Z") if start_utc else None,
        "endUtc": end_utc.isoformat().replace("+00:00", "Z") if end_utc else None,
        "durationSeconds": round(duration, 6),
        "intervals": len(samples) - 1,
        "latencyScope": "Read and write percentile fields are percentiles of interval mean service time. Operation write latency fields are supplied histogram bucket upper bounds.",
        "physicality": "block-device",
        "devices": devices,
        "metrics": {
            "slotsPerSecond": round(processed / duration, 6)
            if processed is not None
            else None,
            "slotLag": lag,
            "bytesPerSlot": round(ledger_write_bytes / processed, 6)
            if ledger_write_bytes is not None and processed
            else None,
            "writeAmplification": round(ledger_write_bytes / logical, 6)
            if ledger_write_bytes is not None and logical
            else None,
            "accountsPerSecond": round(metric_values["accountsCreated"] / duration, 6)
            if metric_values["accountsCreated"] is not None
            else None,
            "accountsReadPerSecond": round(metric_values["accountsRead"] / duration, 6)
            if metric_values["accountsRead"] is not None
            else None,
            "accountsWrittenPerSecond": round(
                metric_values["accountsWritten"] / duration, 6
            )
            if metric_values["accountsWritten"] is not None
            else None,
            "compactionReadBytes": metric_values["compactionReadBytes"],
            "compactionWriteBytes": metric_values["compactionWriteBytes"],
            "compactionAmplification": round(comp_write / ingested, 6)
            if comp_write is not None and ingested
            else None,
            "stallSeconds": metric_values["stallSeconds"],
            "snapshotCreateSeconds": metric_values["snapshotCreateSeconds"],
            "snapshotRestoreSeconds": metric_values["snapshotRestoreSeconds"],
            "catchupSeconds": metric_values["catchupSeconds"],
        },
    }


def fixture() -> dict[str, Any]:
    samples = [
        (0.0, [[100, 0, 1000, 10, 200, 0, 2000, 20, 0, 30, 40]]),
        (4.0, [[110, 0, 1400, 25, 230, 0, 3000, 50, 0, 55, 80]]),
        (10.0, [[130, 0, 2200, 45, 300, 0, 5000, 110, 0, 100, 150]]),
    ]
    metrics = {key: None for key in COUNTERS}
    metrics.update(
        {
            "logicalLedgerBytes": 2_000_000,
            "ingestedBytes": 1_000_000,
            "processedSlots": 10,
            "replaySlot": 110,
            "clusterSlot": 112,
        }
    )
    start = datetime(2026, 12, 27, tzinfo=UTC)
    return aggregate(
        samples,
        ["ledger"],
        10.0,
        "fixture",
        metrics,
        {"ledger": {1.0: 90.0, 5.0: 10.0}},
        ["ledger"],
        start,
        start.replace(second=10),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--device",
        action="append",
        default=[],
        help="role=device, repeated for each distinct device",
    )
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--samples", type=int, default=2)
    parser.add_argument(
        "--metrics", help="atomically refreshed local current-counter JSON"
    )
    parser.add_argument(
        "--fixture",
        action="store_true",
        help="emit deterministic anonymous example without reading the host",
    )
    args = parser.parse_args(argv)
    try:
        if args.fixture:
            if args.device or args.metrics:
                fail("--fixture cannot be combined with device or metrics inputs")
            report = fixture()
        else:
            mappings = [parse_device(value) for value in args.device]
            if (
                not mappings
                or not math.isfinite(args.interval)
                or args.interval <= 0
                or args.samples < 2
            ):
                fail(
                    "supply at least one device, a positive interval, and at least two samples"
                )
            roles, names = zip(*mappings)
            if len(set(roles)) != len(roles) or len(set(names)) != len(names):
                fail("each role and each device must be mapped exactly once")
            validate_topology(names)
            expected_duration = args.interval * (args.samples - 1)
            tolerance = min(2.0, expected_duration * 0.02)
            start_utc = datetime.now(UTC)
            sidecar_start = (
                read_sidecar(args.metrics, start_utc, tolerance)
                if args.metrics
                else None
            )
            started = time.monotonic()
            samples = [(started, [read_stat(name) for name in names])]
            for _ in range(args.samples - 1):
                time.sleep(args.interval)
                samples.append((time.monotonic(), [read_stat(name) for name in names]))
            elapsed = time.monotonic() - started
            end_utc = datetime.now(UTC)
            sidecar_end = (
                read_sidecar(args.metrics, end_utc, tolerance) if args.metrics else None
            )
            metric_values, histograms = metric_deltas(sidecar_start, sidecar_end)
            if set(histograms).difference(names):
                fail("histogram has an unmapped device")
            report = aggregate(
                samples,
                list(roles),
                elapsed,
                "linux",
                metric_values,
                histograms,
                list(names),
                start_utc,
                end_utc,
            )
        json.dump(report, sys.stdout, sort_keys=True, separators=(",", ":"))
        sys.stdout.write("\n")
        return 0
    except ValueError as error:
        print(f"validator_io: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
