import io
import json
import sys
import unittest
from unittest.mock import Mock, patch

from scripts import interop_retest


class ReviewedGateTests(unittest.TestCase):
    def setUp(self):
        self.target = interop_retest.load_targets()[0]
        contract = interop_retest.fixture_contract()
        self.reviewed = [
            {
                "sdk": self.target["package"],
                "version": "1.98.4",
                "outcomes": [
                    {
                        "transaction": tx,
                        "format": fmt,
                        "result": "passed" if fmt == "v2" else "failed",
                    }
                    for tx, fmt in contract.items()
                ],
            }
        ]

    def reviewed_file(self, rows):
        return Mock(read_text=Mock(return_value=json.dumps(rows)))

    def test_unreviewed_versions_excludes_a_complete_review(self):
        with (
            patch.object(interop_retest, "REVIEWED", self.reviewed_file(self.reviewed)),
            patch.object(
                interop_retest,
                "locked_versions",
                return_value=["1.99.0", "1.98.4", "1.70.3", "1.98.4"],
            ),
        ):
            self.assertCountEqual(
                interop_retest.unreviewed_versions(self.target), ["1.70.3", "1.99.0"]
            )

    def test_unreviewed_versions_does_not_match_other_sdk_or_version(self):
        rows = self.reviewed + [
            {"sdk": "@solana/kit", "version": "1.99.0", "outcomes": self.reviewed[0]["outcomes"]},
            {
                "sdk": self.target["package"],
                "version": "9.9.9",
                "outcomes": self.reviewed[0]["outcomes"],
            },
        ]
        with (
            patch.object(interop_retest, "REVIEWED", self.reviewed_file(rows)),
            patch.object(interop_retest, "locked_versions", return_value=["1.98.4", "1.99.0"]),
        ):
            self.assertEqual(interop_retest.unreviewed_versions(self.target), ["1.99.0"])

    def test_unreviewed_versions_rejects_malformed_and_duplicate_rows(self):
        malformed = self.reviewed + [{"sdk": self.target["package"], "version": "latest"}]
        duplicate = self.reviewed + [self.reviewed[0].copy()]
        incomplete = [dict(self.reviewed[0], outcomes=self.reviewed[0]["outcomes"][1:])]
        for rows in (malformed, duplicate, incomplete):
            with (
                self.subTest(rows=rows),
                patch.object(interop_retest, "REVIEWED", self.reviewed_file(rows)),
                self.assertRaises(ValueError),
            ):
                interop_retest.unreviewed_versions(self.target)

    def test_result_reports_reviewed_v2_loss_and_keeps_reference_gate(self):
        tx, fmt = next(
            (tx, fmt) for tx, fmt in interop_retest.fixture_contract().items() if fmt == "v2"
        )
        control_tx = next(
            item
            for item, item_format in interop_retest.fixture_contract().items()
            if item_format != "v2"
        )
        baseline = self.complete_run(self.target, self.target["baseline"], {control_tx})
        requested = self.complete_run(self.target, "9.9.9", set())
        preview = self.complete_run(self.target, self.target["preview"], {tx})

        def runs(_target, version, _runner):
            return {
                baseline["version"]: baseline,
                requested["version"]: requested,
                preview["version"]: preview,
            }[version]

        with (
            patch.object(interop_retest, "run_probe", side_effect=runs),
            patch.object(interop_retest, "expected_passes", return_value=set()),
            patch.object(interop_retest, "reviewed_passes", return_value=set()),
            patch.object(
                interop_retest,
                "REVIEWED",
                self.reviewed_file(
                    [dict(self.reviewed[0], version="9.9.9", outcomes=preview["outcomes"])]
                ),
            ),
            patch.object(interop_retest, "affected_records", return_value=[]),
            patch.object(interop_retest, "exact_retest_leads", return_value=[]),
        ):
            report = interop_retest.result(
                self.target, ["9.9.9"], release_info={"npm_version": "9.9.9"}
            )

        self.assertTrue(report["regression"])
        losses = [item for item in report["regressions"] if item.get("kind") == "reviewed_loss"]
        self.assertEqual(len(losses), 1)
        self.assertEqual(losses[0]["transaction"], tx)
        self.assertEqual(losses[0]["version"], "9.9.9")
        self.assertEqual(losses[0]["format"], fmt)
        self.assertTrue(any(item.get("kind") == "reference_gap" for item in report["regressions"]))

    def test_daily_run_keeps_references_but_skips_a_review_with_zero_passes(self):
        target = self.target
        zero = self.complete_run(target, "1.98.4", set())
        reviews = [dict(self.reviewed[0], outcomes=zero["outcomes"])]
        with (
            patch.object(sys, "argv", ["retest", "--package", target["package"], "--unreviewed"]),
            patch.object(sys, "stdout", new_callable=io.StringIO) as stdout,
            patch.object(interop_retest, "REVIEWED", self.reviewed_file(reviews)),
            patch.object(interop_retest, "locked_versions", return_value=["1.98.4", "1.98.2"]),
            patch.object(interop_retest, "release", return_value={}),
            patch.object(
                interop_retest,
                "npm_channels",
                return_value=[{"channel": "stable", "tag": "latest", "version": "9.9.9"}],
            ),
            patch.object(
                interop_retest,
                "run_probe",
                side_effect=lambda t, v, _: self.complete_run(
                    t, v, set(interop_retest.fixture_contract())
                ),
            ),
        ):
            interop_retest.main()
        (group,) = json.loads(stdout.getvalue())["runs"]
        self.assertEqual(group["unreviewed_versions"], ["1.98.2"])
        self.assertCountEqual(
            [row["version"] for row in group["runs"]],
            ["1.98.2", "9.9.9", target["baseline"], target["preview"]],
        )

    def complete_run(self, target, version, passed):
        contract = interop_retest.fixture_contract()
        outcomes = [
            {"transaction": tx, "format": fmt, "result": "passed" if tx in passed else "failed"}
            for tx, fmt in contract.items()
        ]
        return {
            "package": target["package"],
            "version": version,
            "fixtures": len(outcomes),
            "passed": len(passed),
            "controls_passed": sum(tx in passed and fmt != "v2" for tx, fmt in contract.items()),
            "v2_passed": sum(tx in passed and fmt == "v2" for tx, fmt in contract.items()),
            "outcomes": outcomes,
            "complete": True,
        }


if __name__ == "__main__":
    unittest.main()
