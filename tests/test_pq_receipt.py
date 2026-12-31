import json
import subprocess
import sys
import unittest
from copy import deepcopy
from unittest.mock import patch

from compat.pq import receipt
from verification import runtime


class VerificationReceiptTests(unittest.TestCase):
    def setUp(self):
        self.vectors = json.loads((receipt.COMPAT / "pq-vectors.json").read_text())["vectors"]
        self.report = {
            "tested": 6, "passed": 6, "positive_passed": 3, "negative_rejected": 3,
            "outcomes": [
                {"vector": v["vector"], "bytes": v["bytes"], "expected": v["expected"],
                 "result": "verified" if v["expected"] == "verify" else "rejected"}
                for v in self.vectors
            ],
        }

    def test_release_receipt_stays_out_of_scoring_even_on_full_verification(self):
        with patch.object(receipt, "run_bounded", side_effect=[
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, json.dumps(self.report, indent=2)),
        ]):
            result, status = receipt.verify_project("PQ402/PQ402")
        self.assertEqual(status, 0)
        self.assertEqual(result["project"], "pq402/pq402")
        self.assertEqual(result["operation"], "verification_only")
        self.assertFalse(result["scored"])
        self.assertEqual(result["report"], self.report)
        self.assertEqual(result["inputs_sha256"]["pq-vectors.json"], receipt.SUITE_SHA256)
        self.assertIn("verify.mjs", result["inputs_sha256"])
        self.assertNotIn("pq_runtime", result)
        for repo in ("pq402/pq402", "anza-xyz/kit"):
            self.assertFalse(runtime.pq_runtime_passed(repo, {"pq_runtime": result}))

    def test_no_fallback_to_shared_package_reference_or_source(self):
        with patch.object(receipt, "run_bounded") as run:
            for name in ("anza-xyz/kit", "solana-foundation/explorer", "reference", "../pq402"):
                with self.assertRaises(ValueError):
                    receipt.verify_project(name)
            with patch.object(receipt, "SUITE_SHA256", "0" * 64):
                with self.assertRaisesRegex(ValueError, "reviewed inputs"):
                    receipt.verify_project("pq402/pq402")
            with patch.object(receipt, "VERIFIERS", {"pq402/pq402": ("pq402", "@pq402xyz/sdk", "0.12.0", "")}):
                with self.assertRaisesRegex(ValueError, "direct release"):
                    receipt.verify_project("pq402/pq402")
            run.assert_not_called()

    def test_error_on_negative_is_a_failure_and_setup_is_distinct(self):
        self.report["outcomes"][-1].update(result="error", error="decoder failed")
        self.report.update(passed=5, negative_rejected=2)
        receipt.validate_report(self.report, self.vectors, 1)
        for status in (0, 2):
            with self.assertRaises(ValueError):
                receipt.validate_report(self.report, self.vectors, status)
        self.report.update(passed=6, negative_rejected=3)
        with self.assertRaises(ValueError):
            receipt.validate_report(self.report, self.vectors, 0)

    def test_exact_inventory_and_typed_counts(self):
        for key, value in (("vector", "other"), ("bytes", True), ("expected", "reject"),
                           ("result", "unknown"), ("error", "unexpected")):
            report = deepcopy(self.report)
            report["outcomes"][0][key] = value
            with self.assertRaises(ValueError):
                receipt.validate_report(report, self.vectors, 0)
        for rows in (self.report["outcomes"][:-1], self.report["outcomes"] * 2,
                     [self.report["outcomes"][0]] * 6):
            with self.assertRaises(ValueError):
                receipt.validate_report({**self.report, "outcomes": rows}, self.vectors, 0)
        with self.assertRaises(ValueError):
            receipt.validate_report({**self.report, "tested": 6.0}, self.vectors, 0)

    def test_replay_checks_each_outcome_and_provenance(self):
        saved = json.loads((receipt.COMPAT / "pq402/verification.json").read_text())
        observed = {**saved, "tested_at": "2027-01-01T00:00:00Z"}
        self.assertTrue(receipt.matches_baseline(observed))
        for key, value in (("version", "0.12.0"), ("scored", 0), ("inputs_sha256", {})):
            self.assertFalse(receipt.matches_baseline({**observed, key: value}))
        observed["report"]["outcomes"][1]["error"] = "unrelated exception"
        self.assertFalse(receipt.matches_baseline(observed))

    def test_matching_edits_cannot_rebind_the_receipt(self):
        saved = json.loads((receipt.COMPAT / "pq402/verification.json").read_text())
        for key, value in (("project", "other/fork"), ("package", "other"), ("version", "1.0.0"),
                           ("operation", "signing"), ("inputs_sha256", {}), ("scored", True)):
            edited = {**saved, key: value}
            with patch.object(receipt.Path, "read_text", autospec=True, side_effect=lambda path:
                              json.dumps(edited) if path.name == "verification.json" else path.read_bytes().decode()):
                self.assertFalse(receipt.matches_baseline({**edited, "tested_at": "2030-01-01T00:00:00Z"}))
        for stamp in ("bad", "2030-01-01T00:00:00", None):
            self.assertFalse(receipt.matches_baseline({**saved, "tested_at": stamp}))

    def test_failed_install_never_runs_verifier(self):
        with patch.object(receipt, "run_bounded", return_value=subprocess.CompletedProcess([], 1)) as run:
            with self.assertRaisesRegex(ValueError, "install failed"):
                receipt.verify_project("pq402/pq402")
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.kwargs["timeout"], 300)

    def test_mode_cannot_update_saved_results(self):
        for other in (["--boundaries"], ["--repo", "pq402/pq402"],
                      ["--only", "pq402"], ["--list-probes"]):
            result = subprocess.run(
                [sys.executable, str(receipt.COMPAT / "run.py"), "--pq-verify", "pq402/pq402", *other],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn("can only be combined", result.stderr)
            self.assertEqual(result.stdout, "")
