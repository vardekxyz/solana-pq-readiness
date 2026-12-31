import json
import math
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from scripts import peak_byte_pressure as peak


def result(timestamp, pressure=0, missing=0):
    return {
        "time": timestamp,
        "measured": 1,
        "missingCu": missing,
        "observedCu": 10,
        "scenarios": [
            {"adoption": adoption, "byteLimited12": pressure if adoption == 100 else 0,
             "cuLimited12": 0, "packed8": 1, "packed12": 2}
            for adoption in peak.ADOPTIONS
        ],
    }


class PeakPressureTests(unittest.TestCase):
    def database(self, rows):
        temp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        temp.close()
        path = Path(temp.name)
        with closing(sqlite3.connect(path)) as db:
            with db:
                db.execute("CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER NOT NULL, result TEXT NOT NULL)")
                for slot, timestamp, value in rows:
                    db.execute("INSERT INTO slots VALUES (?, ?, ?)", (slot, timestamp, json.dumps({**value, "slot": slot})))
        self.addCleanup(path.unlink)
        return path

    def test_ranks_complete_windows_and_uses_nearest_rank(self):
        start = peak.parse_start("2026-12-26T19:53:00Z")
        rows = []
        for minute in range(240):
            for block in range(2):
                rows.append((minute * 1000 + block, start + minute * 60, result(start + minute * 60, pressure=minute)))
        output = peak.analyze(peak.load_minutes(self.database(rows), start, 240), 15, 30)
        self.assertEqual(output["candidateWindows"], 226)
        self.assertEqual(output["rankedWindows"][0]["blocks"], 30)
        self.assertEqual(output["rankedWindows"][0]["minutesWithPressure"], 15)
        self.assertEqual(output["rankedWindows"][0]["scenarios"]["100"]["byteLimited12"], sum(range(225, 240)) * 2)
        self.assertEqual(output["percentile"]["threshold"], sorted(
            row["scenarios"]["100"]["byteLimited12"] for row in output["rankedWindows"]
        )[math.ceil(0.95 * 226) - 1])

    def test_rejects_missing_minute_and_missing_compute(self):
        start = peak.parse_start("2026-12-26T19:53:00Z")
        rows = [(minute, start + minute * 60, result(start + minute * 60)) for minute in range(240) if minute != 10]
        with self.assertRaisesRegex(ValueError, "missing observed minute"):
            peak.load_minutes(self.database(rows), start, 240)
        full = [(minute, start + minute * 60, result(start + minute * 60, missing=1)) for minute in range(240)]
        with self.assertRaisesRegex(ValueError, "no complete window"):
            peak.analyze(peak.load_minutes(self.database(full), start, 240), 15, 1)

    def test_all_fields_match_block_level_windows(self):
        rows = []
        for m in range(16):
            for i in range(2):
                block = result(m * 60, pressure=m % 3)
                for j, case in enumerate(block["scenarios"]):
                    case.update(cuLimited12=i+j, packed8=m+j, packed12=m*2+i)
                rows.append((2*m+i, m*60, block))
        summaries = peak.load_minutes(self.database(rows), 0, 16)
        actual = peak.analyze(summaries, 15, 30)["rankedWindows"]
        expected = [peak.compact([r[2] for r in rows[i:i+30]], i//2, 15) for i in (0, 2)]
        self.assertEqual(sorted(actual, key=lambda w: w["start"]), expected)
        with self.assertRaisesRegex(ValueError, "no complete"):
            peak.analyze(summaries, 15, 31)

    def test_refuses_to_replace_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            peak.write_result(path, {"first": True})
            with self.assertRaises(FileExistsError):
                peak.write_result(path, {"second": True})
            self.assertEqual(json.loads(path.read_text()), {"first": True})


if __name__ == "__main__":
    unittest.main()
