import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts import web_export

ROOT = Path(__file__).resolve().parents[1]


class WebExportContractTests(unittest.TestCase):
    api = web_export

    def snapshot(self, name):
        return json.loads((ROOT / "data" / f"{name}.json").read_text())

    def test_real_head_export_verifies_and_is_versioned(self):
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        with tempfile.TemporaryDirectory(prefix="solpq-web-export-") as temp:
            destination = Path(temp) / "export"
            self.api.export(revision, destination)
            manifest = self.api.verify(destination, revision)
            self.assertEqual(manifest["schemaVersion"], 1)
            self.assertEqual(manifest["revision"], revision)
            self.assertEqual(set(manifest["indexes"]), {"scoreboard", "constellation"})
            self.assertTrue(manifest["files"])
            self.assertTrue((destination / "manifest.json").is_file())
            # A matching digest in an edited manifest cannot rebind the source commit.
            (destination / "NOTICE").write_text("different")
            changed = self.api.manifest(destination, revision)
            (destination / "manifest.json").write_text(json.dumps(changed))
            with self.assertRaisesRegex(ValueError, "source revision"):
                self.api.verify(destination, revision)

    def test_export_rejects_bad_revision_and_existing_destination(self):
        with tempfile.TemporaryDirectory(prefix="solpq-web-export-") as temp:
            destination = Path(temp) / "export"
            with self.assertRaises(ValueError):
                self.api.export("bad", destination)
            tree = subprocess.check_output(
                ["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True
            ).strip()
            with self.assertRaisesRegex(ValueError, "Git commit"):
                self.api.export(tree, destination)
            destination.mkdir()
            revision = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
            ).strip()
            with self.assertRaises(ValueError):
                self.api.export(revision, destination)

    def test_verify_rejects_missing_extra_and_tampered_files(self):
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        for mutation in ("missing", "extra", "tampered"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as temp:
                root = Path(temp) / "export"
                self.api.export(revision, root)
                manifest = json.loads((root / "manifest.json").read_text())
                path = root / next(iter(manifest["files"]))
                if mutation == "missing":
                    path.unlink()
                elif mutation == "extra":
                    (root / "unexpected.txt").write_text("extra")
                else:
                    path.write_bytes(path.read_bytes() + b"changed")
                with self.assertRaises(ValueError):
                    self.api.verify(root, revision)

    def test_verify_rejects_unsupported_version_and_wrong_revision(self):
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "export"
            self.api.export(revision, root)
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["schemaVersion"] = 2
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                self.api.verify(root, revision)
            manifest["schemaVersion"] = 1
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                self.api.verify(root, "0" * 40)

    def test_real_indexes_validate(self):
        for name in ("scoreboard", "constellation"):
            with self.subTest(name=name):
                self.api.validate_index(name, self.snapshot(name))

    def test_index_rejects_unknown_name_or_invalid_total(self):
        with self.assertRaises(ValueError):
            self.api.validate_index("other", self.snapshot("scoreboard"))
        data = self.snapshot("scoreboard")
        data["total_repos"] += 1
        with self.assertRaises(ValueError):
            self.api.validate_index("scoreboard", data)

    def test_index_rejects_invalid_revision_score_and_check_shape(self):
        cases = []
        data = self.snapshot("scoreboard")
        data["repos"][0]["head_sha"] = "not-a-commit"
        cases.append(data)
        data = self.snapshot("scoreboard")
        data["repos"][0]["score"] = -1
        cases.append(data)
        data = self.snapshot("scoreboard")
        data["repos"][0]["checks"] = []
        cases.append(data)
        data = self.snapshot("scoreboard")
        del data["repos"][0]["runtime_status"]
        cases.append(data)
        for invalid in cases:
            with self.subTest(invalid=invalid["repos"][0]):
                with self.assertRaises(ValueError):
                    self.api.validate_index("scoreboard", invalid)

    def test_index_rejects_duplicate_repositories_and_invalid_utc(self):
        data = self.snapshot("scoreboard")
        data["repos"][1]["repo"] = data["repos"][0]["repo"]
        with self.assertRaises(ValueError):
            self.api.validate_index("scoreboard", data)
        data = self.snapshot("constellation")
        data["generated_at"] = "Dec 31, 2026"
        with self.assertRaises(ValueError):
            self.api.validate_index("constellation", data)


if __name__ == "__main__":
    unittest.main()
