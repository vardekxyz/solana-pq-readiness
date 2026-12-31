import copy
import json
import subprocess
import sys
import unittest

from scripts import validator_capture as protocol


class ValidatorStorageProtocolTests(unittest.TestCase):
    def setUp(self):
        self.baseline, self.replay = protocol.fixture_pair()

    def test_compares_fixture_pair_without_private_input(self):
        report = protocol.compare(self.baseline, self.replay)
        self.assertEqual(report["evidence"], "synthetic")
        self.assertEqual(report["workload"], "replay")
        self.assertGreater(report["deviceWriteMBpsDelta"]["ledger"], 0)
        self.assertNotIn("fixture-v1", json.dumps(report))

    def test_rejects_mismatched_comparison_protocol(self):
        changed = copy.deepcopy(self.replay)
        changed["client"]["build"] = "different-build"
        with self.assertRaisesRegex(ValueError, "incompatible client"):
            protocol.compare(self.baseline, changed)

    def test_rejects_overlap_and_unattested_capture(self):
        overlap = copy.deepcopy(self.replay)
        overlap["report"]["startUtc"] = self.baseline["report"]["startUtc"]
        overlap["report"]["endUtc"] = self.baseline["report"]["endUtc"]
        with self.assertRaisesRegex(ValueError, "overlap"):
            protocol.compare(self.baseline, overlap)
        invalid = copy.deepcopy(self.baseline)
        invalid["operatorAttestation"] = False
        with self.assertRaisesRegex(ValueError, "attestation"):
            protocol.validate_capture(invalid)

    def test_rejects_private_or_unknown_capture_fields(self):
        invalid = copy.deepcopy(self.baseline)
        invalid["hostname"] = "private-validator"
        with self.assertRaisesRegex(ValueError, "capture fields"):
            protocol.validate_capture(invalid)

    def test_requires_matching_topology_and_coherent_report_numbers(self):
        invalid = copy.deepcopy(self.baseline)
        invalid["storageTopology"]["accounts"] = "dedicated-block-device"
        with self.assertRaisesRegex(ValueError, "topology"):
            protocol.validate_capture(invalid)
        invalid = copy.deepcopy(self.baseline)
        invalid["report"]["devices"][0]["busyPct"] = 101
        with self.assertRaisesRegex(ValueError, "utilization"):
            protocol.validate_capture(invalid)
        invalid = copy.deepcopy(self.baseline)
        invalid["report"]["devices"][0]["writeMBps"] = None
        with self.assertRaisesRegex(ValueError, "missing core"):
            protocol.validate_capture(invalid)

    def test_requires_measurement_provenance_but_allows_empty_metrics(self):
        measured = copy.deepcopy(self.baseline)
        measured["evidence"] = "measured"
        measured["report"]["source"] = "linux"
        measured["client"]["build"] = "v2.1.0"
        measured.pop("adapter")
        with self.assertRaisesRegex(ValueError, "adapter"):
            protocol.validate_capture(measured)
        measured["report"]["metrics"] = {
            key: None for key in measured["report"]["metrics"]
        }
        with self.assertRaisesRegex(ValueError, "adapter"):
            protocol.validate_capture(measured)
        for key in ("p95OperationWriteMs", "p99OperationWriteMs"):
            measured["report"]["devices"][0][key] = None
        protocol.validate_capture(measured)
        measured["client"]["build"] = "latest1"
        with self.assertRaisesRegex(ValueError, "versioned"):
            protocol.validate_capture(measured)

    def test_sampling_matches_report(self):
        for key, value in (("samples", 200), ("intervalSeconds", 1)):
            capture = copy.deepcopy(self.baseline)
            capture["sampling"][key] = value
            with self.assertRaisesRegex(ValueError, "sampling"):
                protocol.validate_capture(capture)

    def test_requires_equal_roles_and_half_open_ranges(self):
        changed = copy.deepcopy(self.replay)
        changed["report"]["devices"].append(
            copy.deepcopy(changed["report"]["devices"][0])
        )
        changed["report"]["devices"][-1]["role"] = "accounts"
        changed["storageTopology"]["accounts"] = "dedicated-block-device"
        with self.assertRaisesRegex(ValueError, "device roles"):
            protocol.compare(self.baseline, changed)
        self.replay["report"]["startUtc"] = self.baseline["report"]["endUtc"]
        self.replay["report"]["endUtc"] = "2026-12-27T00:00:20Z"
        protocol.compare(self.baseline, self.replay)

    def test_cli_fixture(self):
        completed = subprocess.run(
            [sys.executable, "scripts/validator_capture.py", "--fixture"],
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(json.loads(completed.stdout)["schemaVersion"], 1)


if __name__ == "__main__":
    unittest.main()
