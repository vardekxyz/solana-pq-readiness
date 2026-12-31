import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "fee_order_sensitivity", ROOT / "scripts" / "fee_order_sensitivity.py"
)
assert SPEC and SPEC.loader
study = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(study)


def row(bucket, original, pq, cu, fee, signatures=1):
    return {
        "bucket": bucket,
        "originalBytes": original,
        "pqBytes": pq,
        "cu": cu,
        "fee": fee,
        "signatures": signatures,
    }


class FeeOrderSensitivityTests(unittest.TestCase):
    def reference(self, rows):
        observed_cases = []
        for adoption in study.ADOPTIONS:
            for cap in study.CAPS:
                observed_cases.append(study.pack(rows, cap, adoption))
        return {
            "observedBlocks": 1,
            "blocks": 1,
            "rows": len(rows),
            "firstSlot": 7,
            "lastSlot": 7,
            "manifestSha256": "fixture",
            "perSlot": [
                {
                    "slot": 7,
                    "baseline": {"packed": len(rows)},
                    "cases": observed_cases,
                }
            ],
        }

    def run_study(self, rows, alter=None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            evidence = {"slot": 7, "fees": rows}
            if alter:
                alter(evidence)
            (path / "7.json").write_text(json.dumps(evidence))
            return study.study(self.reference(rows), path)

    def test_reconciles_every_observed_pair_and_keeps_stable_fee_ties(self):
        rows = [
            row(0, 100, 9000, 1, 5000),
            row(1, 100, 9000, 1, 10000),
            row(2, 100, 9000, 1, 10000),
        ]
        result = self.run_study(rows)
        self.assertEqual(result["reconciliation"], {"observedOrderPairs": 8, "expectedPairs": 8})
        self.assertEqual(result["reference"]["rows"], 3)
        self.assertEqual(study.reorder(rows, "leader-proxy-descending")[0], rows[1])
        self.assertEqual(study.reorder(rows, "leader-proxy-descending")[1], rows[2])

    def test_rejects_mismatched_evidence_slot_and_observed_values(self):
        rows = [row(0, 100, 9000, 1, 5000)]
        with self.assertRaisesRegex(ValueError, "Evidence slot mismatch"):
            self.run_study(rows, lambda evidence: evidence.__setitem__("slot", 8))
        reference = self.reference(rows)
        reference["perSlot"][0]["cases"][0]["packed"] += 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "7.json").write_text(json.dumps({"slot": 7, "fees": rows}))
            with self.assertRaisesRegex(ValueError, "Observed-order reconciliation"):
                study.study(reference, path)

    def test_rejects_reference_row_count_that_does_not_match_evidence(self):
        rows = [row(0, 100, 9000, 1, 5000)]
        reference = self.reference(rows)
        reference["rows"] = 2
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "7.json").write_text(json.dumps({"slot": 7, "fees": rows}))
            with self.assertRaisesRegex(ValueError, "Reference row count"):
                study.study(reference, path)

    def test_refuses_to_replace_an_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            output = path / "output.json"
            study.write_output(output, {"first": True})
            self.assertEqual(json.loads(output.read_text()), {"first": True})
            with self.assertRaises(FileExistsError):
                study.write_output(output, {"replacement": True})
            self.assertEqual(json.loads(output.read_text()), {"first": True})
