import json
import unittest
from pathlib import Path

from scripts.token_slot_distribution import summarize


class TokenDistribution(unittest.TestCase):
    def test_includes_zero_and_rejects_duplicate_or_impossible_counts(self):
        row = dict(slot=1, programs={}, measured=5, over12288=2)
        direct = dict(row, slot=2, programs={"Token-2022": dict(measured=3, over12288=2)})
        self.assertEqual(summarize([row, direct])["blocksByOverflowCount"], [(0, 1), (2, 1)])
        with self.assertRaisesRegex(ValueError, "unique"):
            summarize([row, row])
        with self.assertRaisesRegex(ValueError, "inconsistent"):
            summarize([dict(direct, over12288=1)])

    def test_histogram_reconciles_with_published_sample(self):
        report = json.loads((Path(__file__).parents[1] / "data/token-slot-distribution.json").read_text())
        pairs = report["blocksByOverflowCount"]
        self.assertEqual(sum(b for _, b in pairs), 122430)
        self.assertEqual(sum(n*b for n, b in pairs), 137202)
        self.assertEqual(sum(b for n, b in pairs if n), 32751)
        ranked = [n for n, b in reversed(pairs) for _ in range(b)]
        self.assertEqual(sum(ranked[:1225]), 44909)
