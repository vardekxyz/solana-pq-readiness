import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import validator_demand as demand


def fixture(
    start: str,
    end: str,
    *,
    blocks: int = 1,
    transactions: int = 20,
    observed_cu: int = 9,
    delta: int = 1,
):
    return {
        "start": start,
        "end": end,
        "blocks": blocks,
        "transactions": transactions,
        "missingCu": 0,
        "observedExecutionCu": observed_cu,
        "scenarios": {
            str(adoption): {"packedDelta": delta} for adoption in demand.ADOPTIONS
        },
    }


def result(slot: int, timestamp: int, *, delta: int = 1):
    return {
        "slot": slot,
        "time": timestamp,
        "measured": 20,
        "missingCu": 0,
        "observedCu": 9,
        "scenarios": [
            {
                "adoption": adoption,
                "packed8": 10,
                "packed12": 10 + delta,
                "packedBytes8": adoption * 100,
                "packedBytes12": adoption * 100 + 50,
            }
            for adoption in demand.ADOPTIONS
        ],
    }


def followup_rows_and_fixture():
    start = demand._timestamp(demand.FOLLOWUP_START)
    rows = []
    intervals = []
    for window in range(demand.FOLLOWUP_WINDOWS):
        window_start = start + window * 15 * 60
        interval_rows = [
            demand._journal_row(
                1_000 + window * 15 + minute,
                window_start + minute * 60,
                json.dumps(
                    result(1_000 + window * 15 + minute, window_start + minute * 60)
                ),
            )
            for minute in range(15)
        ]
        rows.extend(interval_rows)
        scenarios = {}
        for adoption in demand.ADOPTIONS:
            scenarios[str(adoption)] = {
                "packedDelta": 15,
                "packedBytes8": adoption * 100 * 15,
                "packedBytes12": (adoption * 100 + 50) * 15,
            }
        intervals.append(
            {
                "start": demand._iso(window_start),
                "end": demand._iso(window_start + 15 * 60),
                "blocks": 15,
                "transactions": 300,
                "missingCu": 0,
                "observedExecutionCu": 135,
                "scenarios": scenarios,
            }
        )
    return rows, intervals


class ValidatorDemandTests(unittest.TestCase):
    def test_summarizes_packed_entry_bytes_without_source_identity(self):
        fixtures = [fixture("2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z")]
        row = result(100, demand._timestamp(fixtures[0]["start"]))
        report = demand.aggregate(
            [demand._journal_row(100, row["time"], json.dumps(row))],
            fixtures,
            minimum_blocks=1,
        )

        self.assertEqual(report["source"], "Helius LaserStream")
        self.assertIn("not measured validator disk I/O", report["scope"])
        self.assertNotIn("slot", json.dumps(report))
        scenario = report["scenarios"][-1]
        self.assertEqual(scenario["adoption"], 100)
        self.assertEqual(
            scenario["eight"],
            {"bytes": 10000, "packed": 10, "p95": 10000, "p99": 10000, "peak": 10000},
        )
        self.assertEqual(scenario["twelve"]["bytes"], 10050)
        self.assertEqual(
            report["intervals"][0]["scenarios"][-1],
            {"adoption": 100, "eight": 10000, "twelve": 10050},
        )

    def test_rejects_mismatched_frozen_counts_and_missing_telemetry(self):
        fixtures = [fixture("2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z")]
        row = result(100, demand._timestamp(fixtures[0]["start"]))
        parsed = demand._journal_row(100, row["time"], json.dumps(row))
        bad_transactions = [dict(parsed, measured=21)]
        with self.assertRaisesRegex(ValueError, "does not match"):
            demand.aggregate(bad_transactions, fixtures, minimum_blocks=1)
        with self.assertRaisesRegex(ValueError, "missing compute"):
            demand.aggregate([dict(parsed, missingCu=1)], fixtures, minimum_blocks=1)

    def test_rejects_mismatched_block_count_and_impossible_packing_arms(self):
        fixtures = [fixture("2026-01-01T00:00:00Z", "2026-01-01T00:15:00Z", blocks=2)]
        timestamp = demand._timestamp(fixtures[0]["start"])
        parsed = demand._journal_row(100, timestamp, json.dumps(result(100, timestamp)))
        with self.assertRaisesRegex(ValueError, "block count"):
            demand.aggregate([parsed], fixtures, minimum_blocks=1)

        malformed = result(100, timestamp)
        malformed["scenarios"][0]["packed8"] = 21
        with self.assertRaisesRegex(ValueError, "exceeds"):
            demand._journal_row(100, timestamp, json.dumps(malformed))
        malformed = result(100, timestamp)
        malformed["scenarios"][0]["packedBytes8"] = demand.PACKING_BYTE_LIMIT + 1
        with self.assertRaisesRegex(ValueError, "block limit"):
            demand._journal_row(100, timestamp, json.dumps(malformed))
        malformed = result(100, timestamp)
        malformed["scenarios"][0].update(packed8=0, packedBytes8=1)
        with self.assertRaisesRegex(ValueError, "zero packed"):
            demand._journal_row(100, timestamp, json.dumps(malformed))
        malformed = result(100, timestamp)
        malformed["scenarios"][0].update(packed8=1, packedBytes8=55)
        with self.assertRaisesRegex(ValueError, "entry overhead"):
            demand._journal_row(100, timestamp, json.dumps(malformed))
        malformed = result(100, timestamp)
        malformed["scenarios"][0]["adoption"] = 10.0
        with self.assertRaisesRegex(ValueError, "adoption"):
            demand._journal_row(100, timestamp, json.dumps(malformed))

    def test_loads_journal_read_only_and_rejects_identity_mismatch(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "journal.sqlite"
        timestamp = demand._timestamp("2026-01-01T00:00:00Z")
        valid = result(100, timestamp)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER NOT NULL, result TEXT NOT NULL)"
            )
            db.execute(
                "INSERT INTO slots VALUES (?, ?, ?)",
                (100, timestamp, json.dumps(valid)),
            )
        self.assertEqual(
            demand.load_journal(path, timestamp, timestamp + 60)[0]["slot"], 100
        )
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "UPDATE slots SET result = ?", (json.dumps(dict(valid, slot=101)),)
            )
        with self.assertRaisesRegex(ValueError, "identity"):
            demand.load_journal(path, timestamp, timestamp + 60)

    def test_frozen_fixtures_are_contiguous_and_complete(self):
        intervals = demand.load_fixture_intervals()
        self.assertEqual(len(intervals), 32)
        self.assertEqual(intervals[0]["start"], "2026-12-26T19:53:00Z")
        self.assertEqual(intervals[-1]["end"], "2026-12-27T03:53:00Z")
        self.assertTrue(
            all(row["missingCu"] == 0 and row["blocks"] >= 4000 for row in intervals)
        )

    def test_followup_rejects_sparse_but_fully_occupied_windows(self):
        rows, fixtures = followup_rows_and_fixture()
        with (
            patch.object(demand, "load_journal", return_value=rows),
            patch.object(demand, "load_followup_intervals", return_value=fixtures),
            self.assertRaisesRegex(ValueError, "insufficient observed blocks"),
        ):
            demand.generate_followup(Path("unused"))

    def test_followup_requires_fixed_windows_minutes_and_packed_byte_references(self):
        rows, fixtures = followup_rows_and_fixture()
        report = demand.aggregate(
            rows,
            fixtures,
            minimum_blocks=1,
            require_occupied_minutes=True,
            require_reference_bytes=True,
        )
        self.assertEqual(report["start"], demand.FOLLOWUP_START)
        self.assertEqual(len(report["intervals"]), demand.FOLLOWUP_WINDOWS)

        missing_minute = rows[:-1]
        missing_fixture = json.loads(json.dumps(fixtures))
        missing_fixture[-1]["blocks"] = 14
        missing_fixture[-1]["transactions"] = 280
        missing_fixture[-1]["observedExecutionCu"] = 126
        for scenario in missing_fixture[-1]["scenarios"].values():
            scenario["packedDelta"] = 14
            scenario["packedBytes8"] = scenario["packedBytes8"] * 14 // 15
            scenario["packedBytes12"] = scenario["packedBytes12"] * 14 // 15
        with self.assertRaisesRegex(ValueError, "all 15 occupied"):
            demand.aggregate(
                missing_minute,
                missing_fixture,
                minimum_blocks=1,
                require_occupied_minutes=True,
                require_reference_bytes=True,
            )

        bad_bytes = json.loads(json.dumps(fixtures))
        bad_bytes[0]["scenarios"]["10"]["packedBytes8"] += 1
        with self.assertRaisesRegex(ValueError, "packed bytes"):
            demand.aggregate(
                rows,
                bad_bytes,
                minimum_blocks=1,
                require_occupied_minutes=True,
                require_reference_bytes=True,
            )

    def test_followup_fixture_schema_requires_adjacent_original_boundary(self):
        _, fixtures = followup_rows_and_fixture()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "followup.json"
        path.write_text(json.dumps({"intervals": fixtures}), encoding="utf-8")
        self.assertEqual(len(demand.load_followup_intervals(path)), 12)
        fixtures[0]["start"] = "2026-12-27T03:54:00Z"
        path.write_text(json.dumps({"intervals": fixtures}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "original sample end"):
            demand.load_followup_intervals(path)


if __name__ == "__main__":
    unittest.main()
