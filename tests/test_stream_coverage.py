import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.stream_coverage import report


END = int(datetime(2026, 12, 27, 4, 0, tzinfo=timezone.utc).timestamp())


class StreamCoverageTests(unittest.TestCase):
    def make_journal(self, rows: list[tuple[int, int]]) -> Path:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "mainnet.sqlite"
        connection = sqlite3.connect(path)
        connection.execute(
            "CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER NOT NULL, result TEXT NOT NULL)"
        )
        connection.executemany(
            "INSERT INTO slots(slot, time, result) VALUES (?, ?, ?)",
            [(slot, timestamp, "{}") for slot, timestamp in rows],
        )
        connection.commit()
        connection.close()
        return path

    def test_complete_run_reports_no_missing_minutes(self) -> None:
        journal = self.make_journal([(slot, END - slot * 60) for slot in range(1440)])
        data = report(journal)
        day = data["windows"]["day"]
        self.assertEqual(day["expectedMinutes"], 1440)
        self.assertEqual(day["observedMinutes"], 1440)
        self.assertEqual(day["missingMinutes"], 0)
        self.assertEqual(day["internalMissingMinutes"], 0)
        self.assertEqual(day["oldestMissingMinutes"], 0)
        self.assertEqual(day["newestMissingMinutes"], 0)
        self.assertEqual(day["longestGapMinutes"], 0)
        self.assertEqual(day["latestRunMinutes"], 1440)

    def test_holes_are_internal_and_latest_run_stops_at_hole(self) -> None:
        journal = self.make_journal(
            [(1, END), (2, END - 60), (3, END - 180), (4, END - 300)]
        )
        day = report(journal)["windows"]["day"]
        self.assertEqual(day["observedMinutes"], 4)
        self.assertEqual(day["missingMinutes"], 1436)
        self.assertEqual(day["newestMissingMinutes"], 0)
        self.assertEqual(day["oldestMissingMinutes"], 1434)
        self.assertEqual(day["internalMissingMinutes"], 2)
        self.assertEqual(day["longestGapMinutes"], 1)
        self.assertEqual(day["latestRunMinutes"], 2)

    def test_oldest_padding_is_not_reported_as_internal_loss(self) -> None:
        journal = self.make_journal([(1, END), (2, END - 60), (3, END - 120)])
        day = report(journal)["windows"]["day"]
        self.assertEqual(day["internalMissingMinutes"], 0)
        self.assertEqual(day["oldestMissingMinutes"], 1437)
        self.assertEqual(day["newestMissingMinutes"], 0)
        self.assertEqual(day["latestRunMinutes"], 3)

    def test_newest_tied_timestamp_is_counted_and_snapshot_freezes_range(self) -> None:
        journal = self.make_journal([(10, END), (11, END), (12, END - 60)])
        current = report(journal)
        self.assertEqual(current["windows"]["day"]["blocks"], 3)
        self.assertEqual(current["windows"]["day"]["firstSlot"], 10)
        self.assertEqual(current["windows"]["day"]["lastSlot"], 12)

        connection = sqlite3.connect(journal)
        connection.execute(
            "INSERT INTO slots(slot, time, result) VALUES (?, ?, ?)",
            (13, END, "{}"),
        )
        connection.commit()
        connection.close()
        frozen = report(journal, snapshot=current)
        self.assertEqual(frozen["windowEnd"], current["windowEnd"])
        self.assertEqual(frozen["windows"]["day"]["blocks"], 3)
        self.assertEqual(frozen["windows"]["day"]["lastSlot"], 12)

    def test_shifted_anchor_counts_empty_newest_bin(self) -> None:
        journal = self.make_journal([(1, END), (2, END - 59)])
        pin = report(journal)
        pin["windowEnd"] = "2026-12-27T04:01:00.000Z"
        day = report(journal, pin)["windows"]["day"]
        self.assertEqual(day["newestMissingMinutes"], 1)
        self.assertEqual(day["latestRunMinutes"], 0)

    def test_lower_boundary_is_exclusive_for_each_window(self) -> None:
        journal = self.make_journal(
            [
                (1, END),
                (2, END - 86400),
                (3, END - 604800),
            ]
        )
        data = report(journal)
        self.assertEqual(data["windows"]["day"]["blocks"], 1)
        self.assertEqual(data["windows"]["week"]["blocks"], 2)

    def test_missing_data_and_snapshot_mismatch_raise(self) -> None:
        journal = self.make_journal([(1, END)])
        pin = report(journal)
        pin["windows"]["day"]["blocks"] += 1
        with self.assertRaisesRegex(ValueError, "blocks"):
            report(journal, pin)
        with self.assertRaisesRegex(ValueError, "windowEnd"):
            report(journal, {"windowEnd": "not-a-date", "windows": {}})

        with self.assertRaisesRegex(ValueError, "empty journal"):
            report(self.make_journal([]))


if __name__ == "__main__":
    unittest.main()
