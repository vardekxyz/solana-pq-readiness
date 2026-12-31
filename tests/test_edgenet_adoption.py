import csv
import gzip
import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "edgenet_adoption", ROOT / "replay" / "edgenet_adoption.py"
)
assert SPEC and SPEC.loader
study = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(study)


def row(block, index, bytes_, signers, message):
    return {
        "block": str(block),
        "index": str(index),
        "bytes": str(bytes_),
        "signers": str(signers),
        "message_bytes": str(message),
    }


class EdgenetAdoptionTests(unittest.TestCase):
    def test_is_nested_and_models_only_selected_transactions(self):
        rows = [study.parse_row(row(1, i, 300, 1 + i % 2, 1_000)) for i in range(100)]
        report = study.summarize(rows)
        cases = {item["adoption"]: item for item in report["scenarios"]}
        self.assertEqual(cases[0]["selectedTransactions"], 0)
        self.assertEqual(cases[100]["selectedTransactions"], 100)
        self.assertLessEqual(cases[10]["selectedTransactions"], cases[25]["selectedTransactions"])
        self.assertLessEqual(cases[25]["selectedTransactions"], cases[50]["selectedTransactions"])
        self.assertGreater(cases[100]["over"]["8192"], 0)
        self.assertEqual(sum(item["transactions"] for item in cases[100]["selectedBySignerCount"]), 100)
        self.assertIn("shreds, FEC sets, or network bytes", report["notMeasured"])

    def test_saved_rows_are_read_offline_and_output_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "rows.csv.gz"
            with gzip.open(source, "wt", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=row(1, 0, 1, 1, 1))
                writer.writeheader()
                writer.writerow(row(1, 0, 257, 1, 193))
            found = study.read_rows(source)
            self.assertEqual(found[0]["pqBytes"], 3927)
            target = Path(folder) / "result.json"
            study.write_output(target, study.summarize(found))
            self.assertEqual(json.loads(target.read_text())["transactions"], 1)
            with self.assertRaises(FileExistsError):
                study.write_output(target, {})

    def test_published_sample(self):
        digest = hashlib.sha256(study.DEFAULT_ROWS.read_bytes()).hexdigest()
        self.assertEqual(digest, "d7bc1d44cf135208ac08d163ee9df472c31d15e5be7c00b8e9859a7cbacd4b78")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "study.json"
            with patch.object(sys, "argv", ["edgenet_adoption", "--out", str(out)]):
                study.main()
            report = json.loads(out.read_text())
        self.assertEqual(report["source"], "saved mainnet non-vote block sample")
        self.assertEqual(report["inputSha256"], digest)
        self.assertEqual(report["transactions"], 85352)
        self.assertEqual(report["scenarios"][1]["selectedTransactions"], 8498)
        self.assertEqual(report["scenarios"][-1]["over"], {"8192": 3487, "12288": 1486})

    def test_normalizes_and_rejects_repeated_or_negative_positions(self):
        first = study.parse_row(row(0, 0, 257, 1, 193))
        alias = study.parse_row(row("00", "00", 257, 1, 193))
        self.assertEqual(first["bucket"], 89)
        self.assertEqual(first, alias)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            study.summarize([first, alias])
        for pos in [(-1, 0), (0, -1)]:
            with self.assertRaisesRegex(ValueError, "invalid"):
                study.parse_row(row(*pos, 257, 1, 193))

    def test_exact_caps_fit_and_custom_inputs_do_not_claim_mainnet(self):
        rows = [
            study.parse_row(row(1, i, 257, 1, size - 3734))
            for i, size in enumerate((8192, 8193, 12288, 12289))
        ]
        report = study.summarize(rows)
        self.assertEqual(report["source"], "operator-supplied rows")
        self.assertEqual(report["scenarios"][-1]["over"], {"8192": 3, "12288": 1})
        self.assertEqual(report, study.summarize(reversed(rows)))

    def test_reference_mismatch_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as folder:
            rows = Path(folder) / "blocks.csv.gz"
            rows.write_bytes(gzip.compress(b"block,index,bytes,signers,message_bytes\n0,0,257,1,193\n"))
            reference = json.loads(study.DEFAULT_ROWS.with_name("blocks.json").read_bytes())
            rows.with_name("blocks.json").write_text(json.dumps(reference))
            out = rows.with_name("report.json")
            with patch.object(study, "DEFAULT_ROWS", rows.resolve()), patch.object(
                sys, "argv", ["edgenet_adoption", "--rows", str(rows), "--out", str(out)]
            ):
                with self.assertRaisesRegex(ValueError, "disagree"):
                    study.main()
            self.assertFalse(out.exists())

    def test_rejects_bad_rows(self):
        with self.assertRaisesRegex(ValueError, "invalid"):
            study.parse_row(row(1, 1, 0, 1, 1))


if __name__ == "__main__":
    unittest.main()
