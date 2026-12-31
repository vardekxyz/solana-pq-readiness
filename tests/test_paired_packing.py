import json
from datetime import datetime
import sqlite3
import unittest

from scripts.paired_packing import FIXTURES, classify, sample as replay_sample


def sample(**overrides):
    value = {
        "packed8": 100,
        "packed12": 104,
        "over8192": 10,
        "over12288": 3,
        "byteLimited8": 2,
        "byteLimited12": 5,
        "cuLimited8": 0,
        "cuLimited12": 0,
        "missingCu": 0,
    }
    value.update(overrides)
    return value


class PairedPackingTests(unittest.TestCase):
    def test_classifies_pressure_in_both_caps(self):
        self.assertEqual(classify(sample()), ("both", 4, 7))

    def test_classifies_only_eight_kib_pressure(self):
        value = sample(byteLimited12=0, packed12=109)
        self.assertEqual(classify(value), ("only8", 9, 7))

    def test_classifies_only_twelve_kib_pressure(self):
        value = sample(byteLimited8=0, byteLimited12=5, packed12=102)
        self.assertEqual(classify(value), ("only12", 2, 7))

    def test_classifies_no_byte_pressure(self):
        value = sample(byteLimited8=0, byteLimited12=0, packed12=107)
        self.assertEqual(classify(value), ("neither", 7, 7))

    def test_allows_a_negative_packing_delta_when_byte_pressure_increases(self):
        value = sample(packed12=98, byteLimited8=2, byteLimited12=11)
        self.assertEqual(classify(value), ("both", -2, 7))

    def test_accounts_for_compute_limited_rows_in_the_delta(self):
        value = sample(
            packed12=111,
            byteLimited8=4,
            byteLimited12=2,
            cuLimited8=3,
            cuLimited12=1,
        )
        self.assertEqual(classify(value), ("both", 11, 7))

    def test_tied_count_can_hide_different_exclusions(self):
        self.assertEqual(classify(sample(packed12=100, byteLimited12=9)), ("both", 0, 7))

    def test_replay_checks_interval_and_selects_full_conversion(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER, result TEXT)")
        start = int(datetime.fromisoformat("2026-01-01T00:00:00Z").timestamp())
        for minute in range(16):
            row = dict(slot=minute, time=start + minute * 60, measured=115, observedCu=100, missingCu=0,
                       scenarios=[sample(adoption=50, packed12=102, byteLimited12=7), sample(adoption=100)])
            db.execute("INSERT INTO slots VALUES (?, ?, ?)", (minute, row["time"], json.dumps(row)))
        # The sixteenth row lies exactly on the excluded upper boundary.
        totals = dict(start="2026-01-01T00:00:00Z", end="2026-01-01T00:15:00Z")
        counts = dict(byteLimited12=75, cuLimited12=0, packedDelta=60, grossGain=60, grossLoss=0,
                      positiveBlocks=15, negativeBlocks=0, tiedBlocks=0)
        interval = dict(**totals, blocks=15, transactions=1725, observedExecutionCu=1500,
                        minutesWithPressure=15, scenarios={"100": counts})
        fixture = dict(intervals=[interval], totals=totals)
        group = replay_sample(db, fixture)["groups"]["both"]
        self.assertEqual((group["blocks"], group["eligibleGain"], group["packedDelta"]), (15, 105, 60))
        counts["packedDelta"] += 1
        with self.assertRaisesRegex(ValueError, "frozen interval"):
            replay_sample(db, fixture)
        db.execute("UPDATE slots SET slot=20 WHERE slot=0")
        with self.assertRaisesRegex(ValueError, "inconsistent block"):
            replay_sample(db, fixture)

    def test_frozen_groups_reconcile_to_both_disjoint_reports(self):
        reports = json.loads((FIXTURES / "paired-packing.json").read_text())["samples"]
        names = ("packing-distribution.json", "packing-followup.json")
        for report, name in zip(reports, names, strict=True):
            totals = json.loads((FIXTURES / name).read_text())["totals"]
            full = totals["scenarios"]["100"]
            groups = report["groups"]
            self.assertEqual(set(groups), {"neither", "only8", "only12", "both"})
            self.assertEqual((report["start"], report["end"]), (totals["start"], totals["end"]))
            self.assertEqual(sum(g["blocks"] for g in groups.values()), totals["blocks"])
            for key, original in (("more", "positiveBlocks"), ("fewer", "negativeBlocks"),
                                  ("tied", "tiedBlocks"), ("packedDelta", "packedDelta"),
                                  ("byteLimited12", "byteLimited12"), ("cuLimited12", "cuLimited12")):
                self.assertEqual(sum(g[key] for g in groups.values()), full[original])
            for group in groups.values():
                self.assertEqual(group["blocks"], group["more"] + group["tied"] + group["fewer"])
                self.assertEqual(group["packedDelta"], group["eligibleGain"] + group["byteLimited8"]
                                 - group["byteLimited12"] + group["cuLimited8"] - group["cuLimited12"])

    def test_rejects_nonzero_missing_compute(self):
        with self.assertRaisesRegex(ValueError, "missingCu"):
            classify(sample(missingCu=1))

    def test_rejects_negative_counts(self):
        for field in sample():
            with self.subTest(field=field):
                with self.assertRaisesRegex(ValueError, field):
                    classify(sample(**{field: -1}))

    def test_rejects_non_integer_counts_and_missing_fields(self):
        for field in sample():
            with self.subTest(field=field):
                value = sample()
                value[field] = 1.5
                with self.assertRaisesRegex(ValueError, field):
                    classify(value)

                value = sample()
                del value[field]
                with self.assertRaisesRegex(ValueError, field):
                    classify(value)

    def test_rejects_negative_eligible_gain(self):
        with self.assertRaisesRegex(ValueError, "over8192"):
            classify(sample(over8192=2, over12288=3, packed12=96))

    def test_rejects_inconsistent_packing_delta(self):
        with self.assertRaisesRegex(ValueError, "packed12|delta"):
            classify(sample(packed12=105))


if __name__ == "__main__":
    unittest.main()
