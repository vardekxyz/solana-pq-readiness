import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ValidatorDeploymentTests(unittest.TestCase):
    def test_published_evidence_keeps_deployment_and_activation_separate(self):
        doc = json.loads((ROOT / "data/validator-deployments.json").read_text())[
            "deployment"
        ]
        self.assertEqual(doc["schema_version"], 1)
        self.assertEqual(doc["cluster"], "Edgenet")
        self.assertTrue(doc["builds"])
        self.assertTrue(doc["activations"])
        for row in doc["builds"]:
            self.assertNotIn("host", row)
            self.assertNotIn("identity", row)
            self.assertRegex(row["commit"], r"^[0-9a-f]{40}$")
            self.assertIn(
                row["snapshot_relation"],
                {"same commit", "different source snapshot", "not indexed"},
            )
            self.assertIn("deployment_parser_relation", row)

    def test_proposal_provenance_matches_protocol_snapshot(self):
        from scripts.validator_deployments import build

        source = json.loads((ROOT / "data/protocol-map.json").read_text())
        proposals = {row["id"]: row["proposal"] for row in source["proposals"]}
        record = build({"nodes": []}, "2026-12-23T00:00:00Z")
        self.assertEqual(record["protocol_snapshot_generated_at"], source["generatedAt"])
        self.assertTrue(record["activations"])
        for row in record["activations"]:
            pr = proposals[row["id"]]
            self.assertEqual(row["proposal_url"], pr["url"])
            self.assertEqual(row["proposal_state"], pr["state"])
            self.assertEqual(row["proposal_merged_at"], pr.get("mergedAt"))

    def test_collector_validates_cached_output_offline(self):
        run = subprocess.run(
            ["python3", "scripts/validator_deployments.py", "--check"],
            cwd=ROOT,
            text=True,
            check=False,
            capture_output=True,
        )
        self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
