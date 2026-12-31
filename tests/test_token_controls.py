import unittest
from unittest.mock import patch

from scripts import token_controls

from scripts.token_controls import (
    FIRST_SLOT,
    LAST_SLOT,
    assert_peak_alignment,
    match_controls,
    normalize_row,
)


def block(slot, non_votes, observed_cu, token_measured=0, token_over=0):
    return normalize_row({
        "slot": slot,
        "nonVotes": non_votes,
        "observedCu": observed_cu,
        "measured": max(token_measured, 1),
        "over12288": token_over,
        "programs": {"Token-2022": {"measured": token_measured, "over12288": token_over}},
    })


class TokenControlsTest(unittest.TestCase):
    def test_outcomes_cannot_change_control_selection(self):
        peak = FIRST_SLOT + 100
        blocks = {
            peak: block(peak, 100, 1000, 900, 800),
            FIRST_SLOT + 101: block(FIRST_SLOT + 101, 100, 1000, 0, 0),
            FIRST_SLOT + 99: block(FIRST_SLOT + 99, 100, 1000, 500, 500),
            FIRST_SLOT + 300: block(FIRST_SLOT + 300, 200, 2000, 0, 0),
        }
        before = match_controls(blocks, [peak])
        blocks[FIRST_SLOT + 101]["tokenMeasured"] = 999999
        blocks[FIRST_SLOT + 101]["tokenOver12288"] = 999999
        self.assertEqual(before, match_controls(blocks, [peak]))
        self.assertEqual(before[0][1], FIRST_SLOT + 99)

    def test_matching_excludes_peaks_and_does_not_reuse_controls(self):
        first, second = FIRST_SLOT + 10, FIRST_SLOT + 20
        blocks = {
            first: block(first, 10, 100),
            second: block(second, 20, 200),
            FIRST_SLOT + 11: block(FIRST_SLOT + 11, 10, 100),
            FIRST_SLOT + 21: block(FIRST_SLOT + 21, 20, 200),
            FIRST_SLOT + 500: block(FIRST_SLOT + 500, 50, 500),
        }
        matches = match_controls(blocks, [first, second])
        controls = [control for _, control, _ in matches]
        self.assertEqual(len(controls), len(set(controls)))
        self.assertTrue(set(controls).isdisjoint({first, second}))

    def test_peak_alignment_requires_the_published_outcome_rows(self):
        slot = FIRST_SLOT + 1
        blocks = {slot: block(slot, 3, 4, 5, 2)}
        assert_peak_alignment(blocks, [{"slot": slot, "measured": 5, "oversized": 2}])
        with self.assertRaisesRegex(ValueError, "align"):
            assert_peak_alignment(blocks, [{"slot": slot, "measured": 5, "oversized": 3}])

    def test_report_reconciles_and_rejects_non_peak_selection(self):
        a, b = FIRST_SLOT, FIRST_SLOT + 1
        blocks = {a: block(a, 5, 40, 4, 3), b: block(b, 6, 50, 2, 1)}
        expected = {"blocks": 2, "tokenMeasured": 6, "tokenOver12288": 4}
        with patch.multiple(token_controls, EXPECTED_POPULATION=expected, EXPECTED_CONTROLS=(b,)):
            report = token_controls.build_report(blocks, [{"slot": a, "measured": 4, "oversized": 3}])
            self.assertEqual(report["pairs"][0]["control"]["slot"], b)
            self.assertEqual(report["aggregate"]["controls"]["token2022"], {"measured": 2, "over12288": 1})
            self.assertEqual(report["population"]["token2022"]["over12288"], 4)
            with self.assertRaisesRegex(ValueError, "ranked"):
                token_controls.build_report(blocks, [{"slot": b, "measured": 2, "oversized": 1}])

    def test_normalize_rejects_impossible_token_counts(self):
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            normalize_row({
                "slot": FIRST_SLOT,
                "nonVotes": 1,
                "observedCu": 1,
                "measured": 1,
                "over12288": 1,
                "programs": {"Token-2022": {"measured": 2, "over12288": 1}},
            })


if __name__ == "__main__":
    unittest.main()
