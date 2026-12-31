#!/usr/bin/env python3
"""Publish a fixed LaserStream packing sample as modeled validator ledger demand.

This command reads a local SQLite journal in read-only mode.  It never contacts
an RPC endpoint and it deliberately reports logical packed entry bytes, rather
than block-device writes, SSD wear, or validator disk throughput.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ADOPTIONS = (10, 25, 50, 100)
MINIMUM_OBSERVED_BLOCKS = 4_000
PACKING_BYTE_LIMIT = 5 * 2**20
ENTRY_BYTES = 56
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES = (
    ROOT / "replay/laserstream/fixtures/packing-distribution.json",
    ROOT / "replay/laserstream/fixtures/packing-followup.json",
)
FOLLOWUP_FIXTURE = ROOT / "replay/laserstream/fixtures/validator-followup.json"
FOLLOWUP_START = "2026-12-27T03:53:00Z"
FOLLOWUP_WINDOWS = 12


def _integer(value: Any, name: str) -> int:
    if type(value) is not int or value < 0:
        raise ValueError(f"invalid {name}")
    return value


def _timestamp(value: str) -> int:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError("invalid fixture timestamp") from error
    if parsed.tzinfo != UTC or parsed.second or parsed.microsecond:
        raise ValueError("fixture timestamps must be whole UTC minutes")
    return int(parsed.timestamp())


def _iso(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, UTC).isoformat().replace("+00:00", "Z")


def load_fixture_intervals(
    paths: Iterable[Path] = DEFAULT_FIXTURES,
) -> list[dict[str, Any]]:
    """Load exactly the frozen, contiguous 32x15-minute packing windows."""
    intervals: list[dict[str, Any]] = []
    for path in paths:
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError("unable to read frozen packing fixture") from error
        rows = document.get("intervals") if isinstance(document, dict) else None
        if not isinstance(rows, list):
            raise TypeError("frozen packing fixture has no intervals")
        intervals.extend(rows)
    return _validate_intervals(intervals, expected_count=32)


def _validate_intervals(
    intervals: list[Any],
    *,
    expected_count: int,
    expected_start: str | None = None,
    require_bytes: bool = False,
) -> list[dict[str, Any]]:
    if len(intervals) != expected_count:
        raise ValueError(f"expected exactly {expected_count} frozen packing intervals")
    if expected_start is not None and (
        not intervals or intervals[0].get("start") != expected_start
    ):
        raise ValueError("temporal replication must begin at the original sample end")
    previous_end: int | None = None
    for interval in intervals:
        if not isinstance(interval, dict):
            raise TypeError("invalid frozen packing interval")
        start = _timestamp(interval.get("start"))
        end = _timestamp(interval.get("end"))
        if end - start != 15 * 60 or previous_end not in (None, start):
            raise ValueError(
                "frozen packing intervals must be contiguous 15-minute windows"
            )
        previous_end = end
        _integer(interval.get("blocks"), "fixture blocks")
        _integer(interval.get("transactions"), "fixture transactions")
        if interval.get("missingCu") != 0:
            raise ValueError("frozen packing interval has missing compute telemetry")
        _integer(interval.get("observedExecutionCu"), "fixture observed execution CU")
        scenarios = interval.get("scenarios")
        if not isinstance(scenarios, dict) or set(scenarios) != {
            str(x) for x in ADOPTIONS
        }:
            raise ValueError("invalid frozen packing scenarios")
        for adoption in ADOPTIONS:
            value = scenarios[str(adoption)]
            if not isinstance(value, dict):
                raise TypeError("invalid frozen packing scenario")
            _integer(value.get("packedDelta"), "fixture packed delta")
            if require_bytes:
                _integer(value.get("packedBytes8"), "fixture packed bytes at 8 KiB")
                _integer(value.get("packedBytes12"), "fixture packed bytes at 12 KiB")
    return intervals  # type: ignore[return-value]


def load_followup_intervals(path: Path = FOLLOWUP_FIXTURE) -> list[dict[str, Any]]:
    """Load the fixed, adjacent 12x15-minute temporal replication windows."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            "unable to read frozen temporal replication fixture"
        ) from error
    intervals = document.get("intervals") if isinstance(document, dict) else None
    if not isinstance(intervals, list):
        raise TypeError("frozen temporal replication fixture has no intervals")
    return _validate_intervals(
        intervals,
        expected_count=FOLLOWUP_WINDOWS,
        expected_start=FOLLOWUP_START,
        require_bytes=True,
    )


def _journal_row(slot: Any, timestamp: Any, raw: Any) -> dict[str, Any]:
    if type(slot) is not int or type(timestamp) is not int or not isinstance(raw, str):
        raise ValueError("invalid journal row")
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("invalid journal JSON") from error
    if (
        not isinstance(result, dict)
        or result.get("slot") != slot
        or result.get("time") != timestamp
    ):
        raise ValueError("journal identity mismatch")
    for key in ("measured", "missingCu", "observedCu"):
        _integer(result.get(key), key)
    scenarios = result.get("scenarios")
    if not isinstance(scenarios, list) or len(scenarios) != len(ADOPTIONS):
        raise ValueError("invalid journal scenarios")
    parsed: dict[int, dict[str, int]] = {}
    for scenario in scenarios:
        if not isinstance(scenario, dict):
            raise TypeError("invalid journal scenario")
        adoption = scenario.get("adoption")
        if type(adoption) is not int or adoption not in ADOPTIONS or adoption in parsed:
            raise ValueError("invalid journal scenario adoption")
        values = {
            key: _integer(scenario.get(key), f"scenario {key}")
            for key in ("packed8", "packed12", "packedBytes8", "packedBytes12")
        }
        for arm in ("8", "12"):
            packed, packed_bytes = values[f"packed{arm}"], values[f"packedBytes{arm}"]
            if packed > result["measured"]:
                raise ValueError("packed count exceeds measured transactions")
            if packed_bytes > PACKING_BYTE_LIMIT:
                raise ValueError("packed bytes exceed modeled block limit")
            if packed_bytes < packed * ENTRY_BYTES:
                raise ValueError("packed bytes omit modeled entry overhead")
            if packed == 0 and packed_bytes:
                raise ValueError("zero packed count has nonzero packed bytes")
        parsed[adoption] = values
    if set(parsed) != set(ADOPTIONS):
        raise ValueError("incomplete journal scenarios")
    return {
        "slot": slot,
        "time": timestamp,
        "measured": result["measured"],
        "missingCu": result["missingCu"],
        "observedCu": result["observedCu"],
        "scenarios": parsed,
    }


def load_journal(db_path: Path, start: int, end: int) -> list[dict[str, Any]]:
    """Read only the predeclared sample, without returning source identities."""
    try:
        uri = db_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as database:
            source = database.execute(
                "SELECT slot, time, result FROM slots WHERE time >= ? AND time < ? ORDER BY time, slot",
                (start, end),
            )
            rows = [_journal_row(*row) for row in source]
    except sqlite3.Error as error:
        raise ValueError("unable to read journal") from error
    if not rows:
        raise ValueError("journal has no rows for frozen sample")
    slots = [row["slot"] for row in rows]
    if len(set(slots)) != len(slots):
        raise ValueError("journal has duplicate slots")
    return rows


def _nearest_rank(values: list[int], percentile: int) -> int:
    if not values:
        raise ValueError("cannot calculate percentile from empty sample")
    index = (len(values) * percentile + 99) // 100 - 1
    return sorted(values)[index]


def _summarize(rows: list[dict[str, Any]], adoption: int, arm: str) -> dict[str, int]:
    byte_key = f"packedBytes{arm}"
    count_key = f"packed{arm}"
    values = [row["scenarios"][adoption][byte_key] for row in rows]
    return {
        "bytes": sum(values),
        "packed": sum(row["scenarios"][adoption][count_key] for row in rows),
        "p95": _nearest_rank(values, 95),
        "p99": _nearest_rank(values, 99),
        "peak": max(values),
    }


def aggregate(
    rows: list[dict[str, Any]],
    fixtures: list[dict[str, Any]],
    *,
    minimum_blocks: int = MINIMUM_OBSERVED_BLOCKS,
    require_occupied_minutes: bool = False,
    require_reference_bytes: bool = False,
) -> dict[str, Any]:
    """Validate the frozen sample and return a public, aggregate-only artifact."""
    if minimum_blocks < 1:
        raise ValueError("minimum blocks must be positive")
    buckets: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[row["time"] // 60].append(row)
    output_intervals: list[dict[str, Any]] = []
    for fixture in fixtures:
        start = _timestamp(fixture["start"])
        end = _timestamp(fixture["end"])
        block_rows = [
            row for minute in range(start // 60, end // 60) for row in buckets[minute]
        ]
        if len(block_rows) != fixture["blocks"]:
            raise ValueError(
                "journal block count does not match frozen packing fixture"
            )
        if len(block_rows) < minimum_blocks:
            raise ValueError("frozen interval has insufficient observed blocks")
        if (
            require_occupied_minutes
            and len({row["time"] // 60 for row in block_rows}) != 15
        ):
            raise ValueError(
                "temporal replication interval lacks all 15 occupied minutes"
            )
        for field, fixture_field in (
            ("measured", "transactions"),
            ("observedCu", "observedExecutionCu"),
        ):
            if sum(row[field] for row in block_rows) != fixture[fixture_field]:
                raise ValueError("journal does not match frozen packing fixture")
        if sum(row["missingCu"] for row in block_rows) != 0:
            raise ValueError("frozen interval has missing compute telemetry")
        scenarios = []
        for adoption in ADOPTIONS:
            delta = sum(
                row["scenarios"][adoption]["packed12"]
                - row["scenarios"][adoption]["packed8"]
                for row in block_rows
            )
            if delta != fixture["scenarios"][str(adoption)]["packedDelta"]:
                raise ValueError(
                    "journal packed counts do not match frozen packing fixture"
                )
            packed8 = sum(
                row["scenarios"][adoption]["packedBytes8"] for row in block_rows
            )
            packed12 = sum(
                row["scenarios"][adoption]["packedBytes12"] for row in block_rows
            )
            if require_reference_bytes and (
                packed8 != fixture["scenarios"][str(adoption)]["packedBytes8"]
                or packed12 != fixture["scenarios"][str(adoption)]["packedBytes12"]
            ):
                raise ValueError(
                    "journal packed bytes do not match temporal replication fixture"
                )
            scenarios.append(
                {
                    "adoption": adoption,
                    "eight": packed8,
                    "twelve": packed12,
                }
            )
        output_intervals.append(
            {
                "start": fixture["start"],
                "blocks": len(block_rows),
                "scenarios": scenarios,
            }
        )
    all_rows = [
        row
        for interval in fixtures
        for minute in range(
            _timestamp(interval["start"]) // 60, _timestamp(interval["end"]) // 60
        )
        for row in buckets[minute]
    ]
    return {
        "schemaVersion": 1,
        "kind": "solpq-validator-demand",
        "scope": "Modeled logical packed entry bytes from fixed finalized LaserStream samples. This is not measured validator disk I/O, SSD wear, shred packing, or physical storage demand.",
        "source": "Helius LaserStream",
        "cluster": "mainnet-beta",
        "commitment": "finalized",
        "start": fixtures[0]["start"],
        "end": _iso(_timestamp(fixtures[-1]["end"])),
        "blocks": len(all_rows),
        "transactions": sum(row["measured"] for row in all_rows),
        "scenarios": [
            {
                "adoption": adoption,
                "eight": _summarize(all_rows, adoption, "8"),
                "twelve": _summarize(all_rows, adoption, "12"),
            }
            for adoption in ADOPTIONS
        ],
        "intervals": output_intervals,
    }


def generate(
    db_path: Path,
    fixture_paths: Iterable[Path] = DEFAULT_FIXTURES,
    *,
    minimum_blocks: int = MINIMUM_OBSERVED_BLOCKS,
) -> dict[str, Any]:
    fixtures = load_fixture_intervals(fixture_paths)
    return aggregate(
        load_journal(
            db_path, _timestamp(fixtures[0]["start"]), _timestamp(fixtures[-1]["end"])
        ),
        fixtures,
        minimum_blocks=minimum_blocks,
    )


def generate_followup(
    db_path: Path, fixture_path: Path = FOLLOWUP_FIXTURE
) -> dict[str, Any]:
    """Generate the fixed temporal replication without arbitrary time arguments."""
    fixtures = load_followup_intervals(fixture_path)
    return aggregate(
        load_journal(
            db_path, _timestamp(fixtures[0]["start"]), _timestamp(fixtures[-1]["end"])
        ),
        fixtures,
        require_occupied_minutes=True,
        require_reference_bytes=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path, help="local LaserStream SQLite journal")
    parser.add_argument(
        "--followup",
        action="store_true",
        help="generate the fixed 2026-12-27 temporal replication",
    )
    args = parser.parse_args()
    report = (
        generate_followup(args.journal) if args.followup else generate(args.journal)
    )
    print(json.dumps(report, separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
