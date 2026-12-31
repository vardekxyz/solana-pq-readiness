import json
import subprocess
import sys
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts import validator_io as io

ROOT = Path(__file__).parents[1]


class ValidatorIoTest(unittest.TestCase):
    def test_fixture_contract_is_anonymous(self):
        result = subprocess.run(
            [sys.executable, "scripts/validator_io.py", "--fixture"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=True,
        )
        report = json.loads(result.stdout)
        self.assertEqual(report["source"], "fixture")
        self.assertEqual(report["kind"], "solpq-validator-io")
        self.assertEqual(report["devices"][0]["role"], "ledger")
        self.assertNotIn("device", report["devices"][0])
        self.assertIn("interval mean", report["latencyScope"])
        self.assertEqual(report["metrics"]["slotLag"], 2.0)
        self.assertEqual(report["devices"][0]["p95OperationWriteMs"], 5.0)
        self.assertTrue(report["startUtc"].endswith("Z"))

    def test_counter_reset_rejected(self):
        with self.assertRaisesRegex(ValueError, "reset"):
            io.aggregate(
                [(0, [[2] * 11]), (1, [[1] * 11])],
                ["ledger"],
                1,
                "fixture",
                {key: None for key in io.COUNTERS},
            )

    def test_duplicate_mapping_rejected(self):
        result = subprocess.run(
            [
                sys.executable,
                "scripts/validator_io.py",
                "--device",
                "ledger=loop0",
                "--device",
                "accounts=loop0",
            ],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("exactly once", result.stderr)

    def test_sector_and_queue_math(self):
        metrics = {key: None for key in io.COUNTERS}
        report = io.aggregate(
            [(0, [[0] * 11]), (2, [[10, 0, 20, 0, 5, 0, 40, 10, 0, 500, 1000]])],
            ["ledger"],
            2,
            "fixture",
            metrics,
        )
        device = report["devices"][0]
        self.assertEqual(device["readMBps"], 0.00512)
        self.assertEqual(device["writeBytes"], 20480)
        self.assertEqual(device["queueDepth"], 0.5)
        self.assertEqual(device["busyPct"], 25.0)

    def test_end_gauges_and_histogram(self):
        captured = datetime.now(UTC)
        start = {
            "capturedAt": captured,
            "counters": {"replaySlot": 90, "clusterSlot": 91},
            "histograms": {"nvme0n1": {1.0: 1}},
        }
        end = {
            "capturedAt": captured + timedelta(seconds=1),
            "counters": {"replaySlot": 100, "clusterSlot": 103},
            "histograms": {"nvme0n1": {1.0: 20}},
        }
        values, histograms = io.metric_deltas(start, end)
        self.assertEqual(values["replaySlot"], 100)
        self.assertEqual(values["clusterSlot"], 103)
        self.assertEqual(histograms["nvme0n1"][1.0], 19)

    def test_histogram_requires_disjoint_format(self):
        captured = datetime.now(UTC).isoformat()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8") as handle:
            json.dump(
                {
                    "capturedAt": captured,
                    "writeLatencyHistogramMs": {"nvme0n1": {"1": 1}},
                },
                handle,
            )
            handle.flush()
            with self.assertRaisesRegex(ValueError, "histogramFormat"):
                io.read_sidecar(handle.name, datetime.now(UTC), 2)

    def test_negative_lag_is_unavailable(self):
        metrics = {key: None for key in io.COUNTERS}
        metrics.update({"replaySlot": 11, "clusterSlot": 10})
        report = io.aggregate(
            [(0, [[0] * 11]), (1, [[1] * 11])], ["ledger"], 1, "fixture", metrics
        )
        self.assertIsNone(report["metrics"]["slotLag"])

    def test_unsafe_device_input_rejected(self):
        result = subprocess.run(
            [sys.executable, "scripts/validator_io.py", "--device", "ledger=../secret"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid device", result.stderr)

    def test_parent_partition_pair_rejected(self):
        original = io.parent_device
        io.parent_device = lambda name: "nvme0n1" if name == "nvme0n1p1" else None
        try:
            with self.assertRaisesRegex(ValueError, "parent device"):
                io.validate_topology(("nvme0n1", "nvme0n1p1"))
        finally:
            io.parent_device = original


if __name__ == "__main__":
    unittest.main()
