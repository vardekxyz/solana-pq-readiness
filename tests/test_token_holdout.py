import copy
import unittest
from unittest.mock import patch

from scripts import token_holdout
from scripts.token_holdout import select_pairs, summarize


def row(slot, token, non_votes=None, cu=None, over=0):
    return {
        "slot": slot,
        "nonVotes": non_votes if non_votes is not None else token * 2 + 1,
        "observedCu": cu if cu is not None else token * 100,
        "measured": token,
        "over12288": over,
        "programs": {
            "Token-2022": {"measured": token, "over12288": over}
        },
    }


class TokenHoldoutTest(unittest.TestCase):
    def test_window_guard_and_bin_edges(self):
        rows = [row(i, n) for i, n in enumerate(
            [0, 1, 9, 10, 49, 50, 99, 100, 167, 168] * 2
        )]
        with patch.multiple(token_holdout, FIRST=0, LAST=19):
            result = token_holdout.report(rows)
            self.assertEqual([b["blocks"] for b in result["bins"]], [2, 4, 4, 4, 4, 2])
            with self.assertRaisesRegex(ValueError, "every slot"):
                token_holdout.report(rows[:-1])
            rows[1]["programs"]["Token-2022"]["over12288"] = 1
            with self.assertRaisesRegex(ValueError, "inconsistent"):
                token_holdout.report(rows)

    def test_peer_tie_prefers_lower_slot(self):
        rows = [row(3, 5), row(2, 10), row(1, 5)]
        self.assertEqual(select_pairs(rows, 1), [(2, 1)])

    def test_selects_highest_direct_volume_and_reuses_no_control(self):
        rows = [
            row(10, 5),
            row(11, 12),
            row(12, 12),
            row(13, 2),
            row(14, 8),
            row(15, 1),
            row(16, 7),
            row(17, 3),
        ]

        pairs = select_pairs(rows, 2)

        self.assertEqual([peak for peak, _ in pairs], [11, 12])
        controls = [control for _, control in pairs]
        self.assertEqual(len(controls), len(set(controls)))
        self.assertTrue(set(controls).isdisjoint({11, 12}))

    def test_ties_use_ascending_slot_and_input_order_does_not_matter(self):
        rows = [
            row(30, 9),
            row(20, 9),
            row(40, 4),
            row(10, 4),
            row(50, 1),
            row(60, 2),
        ]

        pairs = select_pairs(rows, 2)
        shuffled = select_pairs(list(reversed(rows)), 2)

        self.assertEqual([peak for peak, _ in pairs], [20, 30])
        self.assertEqual(pairs, shuffled)

    def test_outcome_changes_do_not_change_cohort_or_matches(self):
        rows = [
            row(100, 8, 80, 800, over=1),
            row(101, 7, 70, 700, over=2),
            row(102, 6, 60, 600, over=3),
            row(103, 5, 50, 500, over=4),
            row(104, 4, 40, 400, over=5),
            row(105, 3, 30, 300, over=3),
            row(106, 2, 20, 200, over=2),
            row(107, 1, 10, 100, over=1),
        ]
        changed = copy.deepcopy(rows)
        for item in changed:
            item["over12288"] = 0
            item["programs"]["Token-2022"]["over12288"] = 0

        self.assertEqual(select_pairs(rows, 2), select_pairs(changed, 2))

    def test_summarize_uses_direct_token_counts_and_handles_missing_program(self):
        rows = [
            row(1, 4, over=2),
            {
                "slot": 2,
                "nonVotes": 9,
                "observedCu": 90,
                "measured": 9,
                "over12288": 3,
                "programs": {},
            },
            row(3, 6, over=1),
        ]

        self.assertEqual(
            summarize(rows), {"blocks": 3, "measured": 10, "over12288": 3}
        )


if __name__ == "__main__":
    unittest.main()
