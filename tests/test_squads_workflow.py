import json
import unittest

from scripts.squads_workflow import OUT, study, workflow


class SquadsWorkflow(unittest.TestCase):
    def test_published_ledger(self):
        self.assertEqual(study(), json.loads(OUT.read_text()))
        self.assertEqual(study()["proposalBytes"], 358)
        self.assertEqual(study()["vaultTransactionBytes"], 285)

    def test_shapes(self):
        # 42 framing + seven keys + four header + six indexes + ten data.
        self.assertEqual(workflow(2, "direct", "member")["peak"], 7754)
        self.assertEqual(workflow(3, "direct", "member")["peak"], 11521)
        split = workflow(3, "split", "member")["steps"]
        self.assertEqual([s["message"] for s in split], [410, 228, 186, 186, 186, 383])
        self.assertEqual([s["signers"] for s in split],
                         [["A"], ["A"], ["A"], ["B"], ["C"], ["C"]])
        packed = workflow(3, "packed", "member")["steps"]
        self.assertEqual([s["message"] for s in packed], [484, 186, 399])
        self.assertEqual([s["signers"] for s in packed], [["A"], ["B"], ["C"]])

    def test_two_voters_together(self):
        self.assertEqual(workflow(2, "pair", "member")["peak"], 8181)
        self.assertEqual(workflow(2, "pair", "ed25519")["peak"], 8278)
        pair = workflow(3, "pair", "member")
        self.assertEqual([s["signers"] for s in pair["steps"]], [["A"], ["B", "C"]])
        self.assertEqual((pair["peak"], pair["total"]), (7915, 12133))

    def test_sponsorship(self):
        for threshold in (2, 3):
            for route in ("direct", "packed", "pair", "split"):
                base = workflow(threshold, route, "member")
                for payer, extra in (("ed25519", 97), ("ml-dsa", 3766)):
                    row = workflow(threshold, route, payer)
                    self.assertEqual(row["peak"], base["peak"] + extra)
                    self.assertEqual(row["total"], base["total"] + extra * len(base["steps"]))
                    self.assertEqual(row["fees"], base["fees"] + 5000 * len(base["steps"]))
