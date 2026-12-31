import hashlib
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("third", ROOT / "scripts/token_third_window.py")
third = importlib.util.module_from_spec(spec)
spec.loader.exec_module(third)


class ThirdWindowTests(unittest.TestCase):
    def make_input(self, root):
        manifest = []
        for offset in range(100):
            slot = third.FIRST_SLOT + offset
            rows = [{"signers": 4, "version": 0, "oneOffSigners": 0, "unfundedSigners": 3, "messageBytes": 900, "altAddressesInlined": 0, "succeeded": True, "programs": ["Token-2022"], "tags": [[1, 8]], "bytes": 15762}]
            artifact = json.dumps({"slot": slot, "hash": f"hash-{slot}", "rows": rows})
            (root / f"{slot}.json").write_text(artifact)
            manifest.append([slot, hashlib.sha256(artifact.encode()).hexdigest()])
        path = root / "manifest.json"
        path.write_text(json.dumps(manifest))
        return path

    def test_summary_rejects_a_changed_frozen_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps([[third.FIRST_SLOT, "0" * 64]]))
            (root / f"{third.FIRST_SLOT}.json").write_text(json.dumps({"slot": third.FIRST_SLOT, "hash": "h", "rows": []}))
            with self.assertRaisesRegex(ValueError, "digest"):
                third.load(manifest, root)

    def test_counts_a_four_signer_burn_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = self.make_input(root)
            digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
            with patch.object(third, "MANIFEST_SHA256", digest):
                report = third.summary(manifest, root)
            self.assertEqual(report["fourSignerFirstBurn"]["measured"], 100)
            self.assertEqual(report["fourSignerFirstBurn"]["blocks"], 100)
            self.assertEqual(report["fourSignerFirstBurn"]["unfundedSigners"], {"3": 100})
