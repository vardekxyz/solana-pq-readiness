#!/usr/bin/env python3
"""Rank complete observed minute windows by modeled 12 KiB byte pressure.

This command reads only a local LaserStream aggregate SQLite journal. It does
not contact RPC or require provider credentials. It treats ``observedCu`` as
an execution-CU proxy and reports modeled packing fields without claiming that
the network was congested or packed transactions in this way.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from itertools import groupby
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_START = "2026-12-26T19:53:00Z"
DEFAULT_MINUTES = 240
DEFAULT_WINDOW_MINUTES = 15
DEFAULT_MIN_BLOCKS = 4000
ADOPTIONS = (10, 25, 50, 100)


def parse_start(value: str) -> int:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo != timezone.utc or parsed.second or parsed.microsecond:
        raise ValueError("start must be a whole UTC minute ending in Z")
    return int(parsed.timestamp())


def scenario(result: dict[str, Any], adoption: int) -> dict[str, int]:
    rows = result.get("scenarios")
    if not isinstance(rows, list):
        raise ValueError("result has no scenarios")
    found = [row for row in rows if isinstance(row, dict) and row.get("adoption") == adoption]
    if len(found) != 1:
        raise ValueError(f"result has no unique {adoption}% scenario")
    expected = ("byteLimited12", "cuLimited12", "packed8", "packed12")
    if any(type(found[0].get(key)) is not int or found[0][key] < 0 for key in expected):
        raise ValueError("invalid scenario totals")
    return {key: found[0][key] for key in expected}


def load_minutes(db_path: Path, start: int, minutes: int, *, breakdown: bool = False) -> dict[int, dict[str, Any]]:
    end = start + minutes * 60
    uri = db_path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute(
            "SELECT slot, time, result FROM slots WHERE time >= ? AND time < ? ORDER BY time, slot",
            (start, end),
        )
        grouped = {}
        slots: set[int] = set()
        for minute, entries in groupby(rows, key=lambda row: row[1] // 60):
            batch = []
            for slot, timestamp, raw in entries:
                if type(slot) is not int or slot in slots:
                    raise ValueError("duplicate or invalid slot")
                slots.add(slot)
                result = json.loads(raw)
                if not isinstance(result, dict) or result.get("time") != timestamp or result.get("slot") != slot:
                    raise ValueError("result identity does not match journal row")
                for field in ("missingCu", "measured", "observedCu"):
                    if type(result.get(field)) is not int or result[field] < 0:
                        raise ValueError(f"invalid {field}")
                batch.append(result)
            grouped[minute] = compact(batch, minute, 1, breakdown=breakdown)
    required = list(range(start // 60, end // 60))
    missing = [minute for minute in required if not grouped.get(minute)]
    if missing:
        raise ValueError(f"missing observed minute bins: {len(missing)}")
    return grouped


def compact(window: list[dict[str, Any]], start_minute: int, window_minutes: int, *, breakdown: bool = False) -> dict[str, Any]:
    fields = ("measured", "missingCu", "observedCu")
    totals = {field: sum(row[field] for row in window) for field in fields}
    scenarios = {}
    for adoption in ADOPTIONS:
        values = [scenario(row, adoption) for row in window]
        scenarios[str(adoption)] = {
            "byteLimited12": sum(row["byteLimited12"] for row in values),
            "cuLimited12": sum(row["cuLimited12"] for row in values),
            "packedDelta": sum(row["packed12"] - row["packed8"] for row in values),
        }
        if breakdown:
            deltas = [row["packed12"] - row["packed8"] for row in values]
            scenarios[str(adoption)].update(
                positiveBlocks=sum(delta > 0 for delta in deltas),
                negativeBlocks=sum(delta < 0 for delta in deltas),
                tiedBlocks=deltas.count(0),
                grossGain=sum(delta for delta in deltas if delta > 0),
                grossLoss=-sum(delta for delta in deltas if delta < 0),
            )
    return {
        "start": datetime.fromtimestamp(start_minute * 60, timezone.utc).isoformat().replace("+00:00", "Z"),
        "end": datetime.fromtimestamp((start_minute + window_minutes) * 60, timezone.utc).isoformat().replace("+00:00", "Z"),
        "blocks": len(window),
        "transactions": totals["measured"],
        "missingCu": totals["missingCu"],
        "observedExecutionCu": totals["observedCu"],
        "minutesWithPressure": len(
            {
                row["time"] // 60
                for row in window
                if scenario(row, 100)["byteLimited12"] > 0
            }
        ),
        "scenarios": scenarios,
    }


def combine(parts: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "start": parts[0]["start"],
        "end": parts[-1]["end"],
        **{field: sum(p[field] for p in parts) for field in
           ("blocks", "transactions", "missingCu", "observedExecutionCu", "minutesWithPressure")},
        "scenarios": {
            key: {field: sum(p["scenarios"][key][field] for p in parts) for field in scenario_fields}
            for key, scenario_fields in parts[0]["scenarios"].items()
        },
    }


def distribution(db_path: Path, start: int, minutes: int = DEFAULT_MINUTES,
                 min_blocks: int = DEFAULT_MIN_BLOCKS, *, with_rolling: bool = False) -> dict[str, Any]:
    """Partition from the requested start. Never shift or omit an ineligible bin."""
    width = DEFAULT_WINDOW_MINUTES
    if start % 60 or minutes <= 0 or minutes % width or min_blocks < 1:
        raise ValueError("require whole minutes, complete 15-minute intervals and a positive block threshold")
    if with_rolling and minutes != DEFAULT_MINUTES:
        raise ValueError("the rolling series requires the fixed 240-minute range")
    bins = load_minutes(db_path, start, minutes, breakdown=True)
    ordered = [bins[key] for key in sorted(bins)]
    intervals = []
    for offset in range(0, minutes, width):
        interval = combine(ordered[offset:offset + width])
        if interval["missingCu"] or interval["blocks"] < min_blocks:
            raise ValueError(f"incomplete compute telemetry or insufficient blocks at {interval['start']}")
        intervals.append(interval)
    report = {
        "schemaVersion": 1,
        "scope": "Modeled 12 KiB minus 8 KiB packed counts per observed block. Gross loss is a positive magnitude.",
        "windowMinutes": width,
        "minimumObservedBlocks": min_blocks,
        "intervals": intervals,
        "totals": combine(intervals),
    }
    if with_rolling:
        ranked = analyze(bins, width, min_blocks)["rankedWindows"]
        # The series encodes time by position. Never silently skip a start.
        if len(ranked) != minutes - width + 1:
            raise ValueError("ineligible rolling window would leave a gap in the series")
        report["rollingByteLimited12At100"] = [
            row["scenarios"]["100"]["byteLimited12"]
            for row in sorted(ranked, key=lambda row: row["start"])
        ]
    return report


def analyze(minutes: dict[int, dict[str, Any]], window_minutes: int, min_blocks: int) -> dict[str, Any]:
    if window_minutes != DEFAULT_WINDOW_MINUTES:
        raise ValueError("this study is predeclared for 15-minute windows")
    bins = sorted(minutes)
    windows = []
    for index in range(len(bins) - window_minutes + 1):
        span = bins[index : index + window_minutes]
        if span != list(range(span[0], span[0] + window_minutes)):
            continue
        parts = [minutes[minute] for minute in span]
        value = combine(parts)
        if value["blocks"] < min_blocks or value["missingCu"]:
            continue
        windows.append(value)
    if not windows:
        raise ValueError("no complete window satisfies the predeclared criteria")
    scores = sorted(value["scenarios"]["100"]["byteLimited12"] for value in windows)
    threshold = scores[math.ceil(0.95 * len(scores)) - 1]
    ranked = sorted(windows, key=lambda value: (-value["scenarios"]["100"]["byteLimited12"], value["start"]))
    return {
        "schemaVersion": 1,
        "scope": "Offline aggregate analysis of sustained modeled byte pressure.",
        "windowMinutes": window_minutes,
        "minimumObservedBlocks": min_blocks,
        "pressureMetric": "100% scenario modeled byteLimited12",
        "percentile": {"method": "nearest-rank", "p": 95, "threshold": threshold},
        "candidateWindows": len(windows),
        "windowsAtOrAboveThreshold": [value for value in ranked if value["scenarios"]["100"]["byteLimited12"] >= threshold],
        "rankedWindows": ranked,
        "limitations": [
            "Observed execution CU excludes scheduler, account-data, verification and timing costs.",
            "Byte exclusions and packed deltas are from the fixed packing model, not observed leader packing.",
            "The aggregate journal cannot establish network-wide congestion or realized throughput.",
        ],
    }


def write_result(path: Path, result: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2, sort_keys=True)
        output.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--minutes", type=int, default=DEFAULT_MINUTES)
    parser.add_argument("--min-blocks", type=int, default=DEFAULT_MIN_BLOCKS)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--distribution", action="store_true",
                        help="report per-block gains and losses in disjoint 15-minute intervals")
    parser.add_argument("--with-rolling", action="store_true",
                        help="include all one-minute starts in a four-hour distribution")
    args = parser.parse_args()
    if args.with_rolling and not args.distribution:
        parser.error("--with-rolling requires --distribution")
    if args.distribution:
        report = distribution(args.db, parse_start(args.start), args.minutes, args.min_blocks,
                              with_rolling=args.with_rolling)
        write_result(args.output, report)
        return
    if args.minutes != DEFAULT_MINUTES or args.min_blocks < 1:
        raise ValueError("this study uses the predeclared 240-minute range and positive block threshold")
    result = analyze(load_minutes(args.db, parse_start(args.start), args.minutes), DEFAULT_WINDOW_MINUTES, args.min_blocks)
    write_result(args.output, result)


if __name__ == "__main__":
    main()
