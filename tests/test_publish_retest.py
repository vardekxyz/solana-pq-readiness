import copy
import json
import tempfile
import unittest
from pathlib import Path

from scripts import publish_retest

COMMIT = "e556fa9656e4333641a727ecec2e34ed2bd2b5ad"


class PublishRetestTests(unittest.TestCase):
    def artifact(self):
        target = next(
            t
            for t in publish_retest.interop_retest.load_targets()
            if t["package"] == "@solana/web3.js"
        )
        versions = ["1.98.4", target["baseline"], "3.2.1", target["preview"]]
        outcomes = [
            {"transaction": tx, "format": fmt, "result": "passed"}
            for tx, fmt in publish_retest.interop_retest.fixture_contract().items()
        ]

        def complete(version):
            return {
                "package": target["package"],
                "version": version,
                "fixtures": 7,
                "passed": 7,
                "controls_passed": 3,
                "v2_passed": 4,
                "complete": True,
                "outcomes": copy.deepcopy(outcomes),
            }

        return {
            "schema_version": 1,
            "advisory": True,
            "generated_at": "2026-12-26T12:45:35.143127+00:00",
            "runs": [
                {
                    "package": target["package"],
                    "latest_version": "3.2.1",
                    "runs": [complete(v) for v in versions],
                }
            ],
        }

    def write(self, data, directory):
        path = Path(directory) / "artifact.json"
        path.write_text(json.dumps(data))
        return path

    def test_imports_only_concise_complete_fixture_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "reviewed.json"
            rows = publish_retest.publish(
                self.write(self.artifact(), directory), "51949633372", COMMIT, output
            )
            self.assertEqual(len(rows), 4)
            self.assertEqual(
                [row["version"] for row in rows],
                ["1.98.4", "1.99.0", "3.2.1", "4.0.0-experimental-20261223183733"],
            )
            self.assertEqual(json.loads(output.read_text()), rows)
            for row in rows:
                self.assertEqual(
                    set(row),
                    {"sdk", "version", "testedAt", "runId", "commit", "outcomes"},
                )
                self.assertEqual(len(row["outcomes"]), 7)
                self.assertTrue(
                    all(
                        set(outcome) == {"transaction", "format", "result"}
                        for outcome in row["outcomes"]
                    )
                )

    def test_published_differences_match_retained_baselines_from_the_same_run(self):
        rows = json.loads(publish_retest.DEFAULT_OUTPUT.read_text())
        targets = {t["package"]: t["baseline"] for t in publish_retest.interop_retest.load_targets()}
        indexed = {(r["sdk"], r["version"], r["runId"]): r for r in rows}
        for row in rows:
            baseline = indexed.get((row["sdk"], targets[row["sdk"]], row["runId"]))
            if not baseline:  # A newer observation may have replaced this baseline.
                continue
            passes = {o["transaction"] for o in baseline["outcomes"] if o["result"] == "passed"}
            misses = [o["transaction"] for o in row["outcomes"]
                      if o["transaction"] in passes and o["result"] == "failed"]
            expected = {"version": baseline["version"], "transactions": misses} if misses else None
            self.assertEqual(row.get("baselineGap"), expected, (row["sdk"], row["version"]))

    def test_baseline_gap_uses_same_run_transaction_identity(self):
        artifact = self.artifact()
        row = artifact["runs"][0]["runs"][0]
        control = next(o for o in row["outcomes"] if o["format"] == "v1")
        control["result"] = "failed"
        row["controls_passed"] -= 1
        row["passed"] -= 1
        with tempfile.TemporaryDirectory() as directory:
            builds = publish_retest.load_artifact(self.write(artifact, directory))
        self.assertEqual(builds[0]["baselineGap"], {
            "version": "1.99.0", "transactions": [control["transaction"]]
        })
        self.assertFalse(any("baselineGap" in build for build in builds[1:]))

    def test_rejects_incomplete_or_substituted_results(self):
        cases = []
        incomplete = self.artifact()
        incomplete["runs"][0]["incomplete"] = ["1.98.4"]
        cases.append(incomplete)
        flagged = self.artifact()
        flagged["runs"][0]["runs"][0]["complete"] = False
        cases.append(flagged)
        missing = self.artifact()
        missing["runs"][0]["runs"][0]["outcomes"].pop()
        cases.append(missing)
        wrong_format = self.artifact()
        wrong_format["runs"][0]["runs"][0]["outcomes"][0]["format"] = "v2"
        cases.append(wrong_format)
        duplicate = self.artifact()
        duplicate["runs"][0]["runs"][1]["version"] = "1.98.4"
        cases.append(duplicate)
        with tempfile.TemporaryDirectory() as directory:
            for case in cases:
                with self.assertRaises(ValueError):
                    publish_retest.publish(
                        self.write(case, directory),
                        "51949633372",
                        COMMIT,
                        Path(directory) / "out.json",
                    )

    def test_rejects_untrusted_release_identifiers(self):
        with self.assertRaises(ValueError):
            publish_retest.publish(Path("unused"), "51949633372/x", COMMIT)
        with self.assertRaises(ValueError):
            publish_retest.publish(Path("unused"), "51949633372", "A" * 40)

    def test_imports_multiple_sdk_groups_with_variable_build_counts(self):
        artifact = self.artifact()
        kit = copy.deepcopy(artifact["runs"][0])
        kit["package"] = "@solana/kit"
        kit["latest_version"] = "8.7.0"
        kit["runs"] = kit["runs"][:2]
        for run, version in zip(
            kit["runs"], ["8.7.0", "8.7.0-experimental-20261222145545"]
        ):
            run["package"] = "@solana/kit"
            run["version"] = version
        artifact["runs"].append(kit)
        with tempfile.TemporaryDirectory() as directory:
            rows = publish_retest.publish(
                self.write(artifact, directory),
                "51949633372",
                COMMIT,
                Path(directory) / "out.json",
            )
        self.assertEqual(len(rows), 6)
        self.assertEqual(
            [
                (row["sdk"], row["version"])
                for row in rows
                if row["sdk"] == "@solana/kit"
            ],
            [
                ("@solana/kit", "8.7.0"),
                ("@solana/kit", "8.7.0-experimental-20261222145545"),
            ],
        )

    def test_rejects_incomplete_groups_missing_required_builds_duplicate_packages_and_non_utc_time(
        self,
    ):
        cases = []
        missing = self.artifact()
        missing["runs"][0]["runs"] = missing["runs"][0]["runs"][:2]
        cases.append(missing)
        duplicate = self.artifact()
        duplicate["runs"].append(copy.deepcopy(duplicate["runs"][0]))
        cases.append(duplicate)
        incomplete = self.artifact()
        incomplete["runs"].append(
            {"package": "@solana/kit", "incomplete": ["8.7.0"], "runs": []}
        )
        cases.append(incomplete)
        non_utc = self.artifact()
        non_utc["generated_at"] = "2026-12-26T12:45:35+01:00"
        cases.append(non_utc)
        with tempfile.TemporaryDirectory() as directory:
            for case in cases:
                with self.assertRaises(ValueError):
                    publish_retest.publish(
                        self.write(case, directory),
                        "51949633372",
                        COMMIT,
                        Path(directory) / "out.json",
                    )

    def test_preserves_other_sdk_rows_and_newer_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "reviewed.json"
            output.write_text(
                json.dumps(
                    [
                        {
                            "sdk": "@solana/kit",
                            "version": "8.7.0",
                            "testedAt": "2026-12-27T00:00:00+00:00",
                            "runId": "1",
                            "commit": "a" * 40,
                            "outcomes": [],
                        },
                        {
                            "sdk": "@solana/web3.js",
                            "version": "1.98.4",
                            "testedAt": "2027-01-01T00:00:00+00:00",
                            "runId": "2",
                            "commit": "b" * 40,
                            "outcomes": [],
                        },
                    ]
                )
            )
            rows = publish_retest.publish(
                self.write(self.artifact(), directory), "51949633372", COMMIT, output
            )
            self.assertEqual(len(rows), 5)
            preserved = next(row for row in rows if row["version"] == "1.98.4")
            self.assertEqual(preserved["runId"], "2")
            self.assertEqual(
                next(row for row in rows if row["sdk"] == "@solana/kit")["runId"], "1"
            )

    def test_retains_every_reviewed_observation_before_replacing_latest(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "reviewed.json"
            history = Path(directory) / "reviewed-retest-history.json"
            old = self.artifact()
            old["generated_at"] = "2026-12-25T12:45:35.143127+00:00"
            publish_retest.publish(
                self.write(old, directory), "1", COMMIT, output, history
            )
            current = self.artifact()
            publish_retest.publish(
                self.write(current, directory), "2", COMMIT, output, history
            )
            observations = json.loads(history.read_text())
            self.assertEqual(len(observations), 8)
            self.assertEqual({row["runId"] for row in observations}, {"1", "2"})

    def test_rejects_malformed_history_before_replacing_latest_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "reviewed.json"
            output.write_text("[]\n")
            history = Path(directory) / "reviewed-retest-history.json"
            history.write_text('{"not": "an array"}\n')
            with self.assertRaises(ValueError):
                publish_retest.publish(
                    self.write(self.artifact(), directory),
                    "1",
                    COMMIT,
                    output,
                    history,
                )
            self.assertEqual(output.read_text(), "[]\n")


if __name__ == "__main__":
    unittest.main()
