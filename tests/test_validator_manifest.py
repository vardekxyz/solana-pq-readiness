import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import validator_capture as protocol

ROOT = Path(__file__).parents[1]


class ValidatorManifestCliTests(unittest.TestCase):
    def setUp(self):
        self.baseline, self.replay = protocol.fixture_pair()

    def write_json(self, directory: Path, name: str, value: object) -> Path:
        path = directory / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def metadata(self, report: dict, workload: str = "baseline") -> dict:
        return {
            "schemaVersion": 1,
            "client": {"name": "agave", "build": "fixture-v1"},
            "os": {"family": "Linux", "kernel": "fixture"},
            "storageTopology": {
                device["role"]: "dedicated-block-device" for device in report["devices"]
            },
            "sampling": {"intervalSeconds": 5, "samples": report["intervals"] + 1},
            "adapter": {"id": "fixture", "revision": "1"},
        }

    def create(
        self,
        directory: Path,
        report: dict,
        metadata: dict,
        name: str,
        attest: bool = True,
    ):
        report_path = self.write_json(directory, name + "-io.json", report)
        metadata_path = self.write_json(directory, name + "-metadata.json", metadata)
        output_path = directory / (name + ".json")
        command = [
            sys.executable,
            "scripts/validator_capture.py",
            "create",
            "--report",
            str(report_path),
            "--metadata",
            str(metadata_path),
            "--workload",
            "baseline" if name == "baseline" else "replay",
            "--slot-start",
            str(100 if name == "baseline" else 110),
            "--slot-end",
            str(110 if name == "baseline" else 120),
            "--output",
            str(output_path),
        ]
        if attest:
            command.append("--attest")
        return subprocess.run(
            command, cwd=ROOT, text=True, capture_output=True, check=False
        ), output_path

    def test_create_writes_private_manifest_and_legacy_compare_accepts_pair(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first = self.create(
                directory,
                self.baseline["report"],
                self.metadata(self.baseline["report"]),
                "baseline",
            )
            second = self.create(
                directory,
                self.replay["report"],
                self.metadata(self.replay["report"], "replay"),
                "replay",
            )
            for result, output in (first, second):
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertTrue(output.exists())
                self.assertEqual(os.stat(output).st_mode & 0o777, 0o600)
                self.assertIn("fixture-v1", output.read_text(encoding="utf-8"))
            compared = subprocess.run(
                [
                    sys.executable,
                    "scripts/validator_capture.py",
                    str(first[1]),
                    str(second[1]),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(compared.returncode, 0, compared.stderr)
            self.assertGreater(
                json.loads(compared.stdout)["deviceWriteMBpsDelta"]["ledger"], 0
            )

    def test_create_requires_explicit_attestation(self):
        with tempfile.TemporaryDirectory() as temporary:
            result, output = self.create(
                Path(temporary),
                self.baseline["report"],
                self.metadata(self.baseline["report"]),
                "baseline",
                attest=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("attest", result.stderr.lower())
            self.assertFalse(output.exists())

    def test_create_rejects_unknown_or_private_metadata(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            metadata = self.metadata(self.baseline["report"])
            metadata["hostname"] = "private-validator"
            result, output = self.create(
                directory, self.baseline["report"], metadata, "unknown"
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(output.exists())
            self.assertNotIn("private-validator", result.stdout + result.stderr)

    def test_create_refuses_to_overwrite_existing_manifest(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            first = self.create(
                directory,
                self.baseline["report"],
                self.metadata(self.baseline["report"]),
                "baseline",
            )
            self.assertEqual(first[0].returncode, 0, first[0].stderr)
            second = self.create(
                directory,
                self.baseline["report"],
                self.metadata(self.baseline["report"]),
                "baseline",
            )
            self.assertNotEqual(second[0].returncode, 0)
            self.assertIn("exist", second[0].stderr.lower())


if __name__ == "__main__":
    unittest.main()
