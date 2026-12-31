import unittest

from scripts.token_concentration import summarize


class ConcentrationTests(unittest.TestCase):
    def test_removes_both_counts_and_keeps_empty_blocks(self):
        shape = dict(slot=1, tags=[[3, 8]], signers=4, programs=["Token-2022"], succeeded=True, bytes=12289)
        fits = dict(shape, slot=2, bytes=12288)
        rows = [shape, shape, dict(shape, tags=[]), fits, dict(shape, slot=2, signers=3)]
        result = summarize([1, 2, 3], rows)
        self.assertEqual(result["sampledBlocks"], 3)
        self.assertEqual(result["overflowRate"], 3 / 4)
        self.assertEqual(result["leaveOneBlockOutRate"], {"min": 0.5, "max": 1})
        self.assertEqual(result["fourSignerFirstBurnOverflows"], 2)
        self.assertEqual(result["blocksWithShapeOverflow"], 1)
        self.assertEqual(result["overflowsInTopBlocks"], {"1": 2, "5": 3, "10": 3})

    def test_undefined_omission_rate_fails(self):
        with self.assertRaisesRegex(ValueError, "no direct"):
            summarize([1, 2], [dict(slot=1, tags=[[0, 8]], bytes=100)])
