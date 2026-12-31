"""Tests for disjoint packing-distribution summaries.

These fixtures deliberately keep one block per minute so the assertions are
about interval boundaries and accounting, rather than the size of the
production journal.
"""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import peak_byte_pressure as peak


def result(timestamp: int, *, delta: int = 0, missing: int = 0) -> dict:
    """Return one journal row with a known 100% packing delta."""

    return {
        "time": timestamp,
        "measured": 12,
        "missingCu": missing,
        "observedCu": 10,
        "scenarios": [
            {
                "adoption": adoption,
                "byteLimited12": 1 if adoption == 100 and delta < 0 else 0,
                "cuLimited12": 0,
                "packed8": 10,
                "packed12": 10 + (delta if adoption == 100 else 0),
            }
            for adoption in peak.ADOPTIONS
        ],
    }


class PackingDistributionTests(unittest.TestCase):
    def database(self, rows):
        temporary = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        temporary.close()
        path = Path(temporary.name)
        with closing(sqlite3.connect(path)) as db:
            with db:
                db.execute(
                    "CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER NOT NULL, result TEXT NOT NULL)"
                )
                for slot, timestamp, value in rows:
                    db.execute(
                        "INSERT INTO slots VALUES (?, ?, ?)",
                        (slot, timestamp, json.dumps({**value, "slot": slot})),
                    )
        self.addCleanup(path.unlink)
        return path

    def rows(self, *, minutes=240, missing_at=None):
        start = peak.parse_start("2026-12-26T19:53:00Z")
        values = []
        for minute in range(minutes):
            delta = 0 if minute < 15 else -1 if minute == 15 else 2
            values.append(
                (
                    minute,
                    start + minute * 60,
                    result(
                        start + minute * 60,
                        delta=delta,
                        missing=1 if minute == missing_at else 0,
                    ),
                )
            )
        return start, values

    def test_disjoint_intervals_keep_boundaries_and_account_for_losses(self):
        start, rows = self.rows()
        output = peak.distribution(self.database(rows), start, minutes=240, min_blocks=1)

        self.assertEqual(len(output["intervals"]), 16)
        self.assertEqual(output["intervals"][0]["start"], "2026-12-26T19:53:00Z")
        self.assertEqual(output["intervals"][0]["end"], "2026-12-26T20:08:00Z")
        self.assertEqual(output["intervals"][1]["start"], "2026-12-26T20:08:00Z")

        first = output["intervals"][0]["scenarios"]["100"]
        self.assertEqual(first["positiveBlocks"], 0)
        self.assertEqual(first["negativeBlocks"], 0)
        self.assertEqual(first["tiedBlocks"], 15)
        self.assertEqual(first["grossGain"], 0)
        self.assertEqual(first["grossLoss"], 0)
        self.assertEqual(first["packedDelta"], 0)

        second = output["intervals"][1]["scenarios"]["100"]
        self.assertEqual(second["positiveBlocks"], 14)
        self.assertEqual(second["negativeBlocks"], 1)
        self.assertEqual(second["tiedBlocks"], 0)
        self.assertEqual(second["grossGain"], 28)
        self.assertEqual(second["grossLoss"], 1)
        self.assertEqual(second["packedDelta"], 27)

        total = output["totals"]["scenarios"]["100"]
        self.assertEqual(total["positiveBlocks"], 224)
        self.assertEqual(total["negativeBlocks"], 1)
        self.assertEqual(total["tiedBlocks"], 15)
        self.assertEqual(total["grossGain"], 448)
        self.assertEqual(total["grossLoss"], 1)
        self.assertEqual(total["packedDelta"], 447)

    def test_rolling_series_matches_two_pass_replay_without_rereading(self):
        start, rows = self.rows()
        db = self.database(rows)
        expected = peak.distribution(db, start, min_blocks=1)
        self.assertNotIn("rollingByteLimited12At100", expected)
        ranked = peak.analyze(peak.load_minutes(db, start, 240), 15, 1)["rankedWindows"]
        expected["rollingByteLimited12At100"] = [
            w["scenarios"]["100"]["byteLimited12"] for w in sorted(ranked, key=lambda w: w["start"])
        ]
        with patch.object(peak, "load_minutes", wraps=peak.load_minutes) as load:
            self.assertEqual(peak.distribution(db, start, min_blocks=1, with_rolling=True), expected)
            load.assert_called_once()

    def test_rolling_series_rejects_missing_intermediate_start(self):
        start, rows = self.rows()
        # Each fixed interval has 16 blocks. The rolling interval starting
        # one minute later misses both extra blocks at the outer edges.
        for minute in [0, *range(29, 240, 15)]:
            timestamp = rows[minute][1]
            rows.append((1000 + minute, timestamp, result(timestamp)))
        db = self.database(rows)
        self.assertEqual(len(peak.distribution(db, start, min_blocks=16)["intervals"]), 16)
        with self.assertRaisesRegex(ValueError, "gap"):
            peak.distribution(db, start, min_blocks=16, with_rolling=True)

    def test_frozen_intervals_reconcile_with_published_totals(self):
        root = Path(__file__).resolve().parents[1]
        fixtures = root / "replay/laserstream/fixtures"
        first = json.loads((fixtures / "packing-distribution.json").read_text())
        later = json.loads((fixtures / "packing-followup.json").read_text())
        self.assertEqual(first["totals"]["end"], later["totals"]["start"])
        self.assertEqual(later["totals"]["start"], "2026-12-26T23:53:00Z")
        self.assertEqual(later["totals"]["end"], "2026-12-27T03:53:00Z")
        for report, expected in (
            (first, (66551, 28995178, 166, 1554, 637501)),
            (later, (66581, 27374974, 130, 1451, 608917)),
        ):
            intervals = report["intervals"]
            self.assertEqual(len(intervals), 16)
            for previous, following in zip(intervals, intervals[1:]):
                self.assertEqual(previous["end"], following["start"])
            totals = report["totals"]
            self.assertEqual(peak.combine(intervals), totals)
            full = totals["scenarios"]["100"]
            self.assertEqual((totals["blocks"], totals["transactions"], full["negativeBlocks"],
                              full["grossLoss"], full["packedDelta"]), expected)
            for row in intervals:
                self.assertEqual(peak.parse_start(row["end"]) - peak.parse_start(row["start"]), 900)
                self.assertGreaterEqual(row["blocks"], 4000)
                self.assertEqual(row["missingCu"], 0)
                self.assertGreater(row["scenarios"]["100"]["packedDelta"], 0)
                for values in row["scenarios"].values():
                    self.assertEqual(values["positiveBlocks"] + values["tiedBlocks"] + values["negativeBlocks"],
                                     row["blocks"])
                    self.assertEqual(values["grossGain"] - values["grossLoss"], values["packedDelta"])

        scores = later["rollingByteLimited12At100"]
        self.assertEqual(len(scores), 226)
        self.assertEqual(scores[::15], [r["scenarios"]["100"]["byteLimited12"] for r in later["intervals"]])
        self.assertEqual(sorted(scores)[214], 4633)  # nearest rank 215 of 226
        self.assertEqual((scores.index(max(scores)), max(scores)), (103, 5764))

    def test_rejects_missing_compute_telemetry(self):
        start, rows = self.rows(missing_at=7)
        with self.assertRaisesRegex(ValueError, "compute telemetry"):
            peak.distribution(self.database(rows), start, minutes=240, min_blocks=1)

    def test_rejects_underfilled_intervals(self):
        start, rows = self.rows()
        with self.assertRaisesRegex(ValueError, "minimum|underfilled|blocks"):
            peak.distribution(self.database(rows), start, minutes=240, min_blocks=16)

    def test_rejects_incomplete_15_minute_duration(self):
        start, rows = self.rows(minutes=239)
        with self.assertRaisesRegex(ValueError, "15|duration|complete"):
            peak.distribution(self.database(rows), start, minutes=239, min_blocks=1)


if __name__ == "__main__":
    unittest.main()
