import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import bench_cpu


def result():
    return {
        "part": "speed",
        "idle": True,
        "runs": 3,
        "agave": {"commit": "a" * 40},
        "verify": {
            "rows": [
                {
                    "scheme": "ML-DSA-44",
                    "path": "Agave",
                    "threads": 2,
                    "per_second": {"median": 12.5},
                },
                {
                    "scheme": "Ed25519",
                    "path": "Agave",
                    "threads": 2,
                    "per_second": {"median": 99},
                },
            ]
        },
        "shred": [{"mib": 1, "data_shreds": 10, "ms": {"median": 2.5}}],
        "machine": {"virtual_machine": False, "physical_cores": 2},
    }


class BenchCpuTests(unittest.TestCase):
    def test_summary_is_anonymous_and_selects_agave_mldsa(self):
        self.assertEqual(
            bench_cpu.summary(result()),
            {
                "schemaVersion": 1,
                "benchmark": "agave-pq",
                "agaveCommit": "a" * 40,
                "runs": 3,
                "virtualMachine": False,
                "physicalCores": 2,
                "verification": {
                    "mldsa44": [{"threads": 2, "transactionsPerSecond": 12.5}],
                    "ed25519": [{"threads": 2, "transactionsPerSecond": 99.0}],
                },
                "shredding": [{"mib": 1, "milliseconds": 2.5, "dataShreds": 10}],
            },
        )

    def test_summary_rejects_busy_or_incomplete_runs(self):
        bad = result()
        bad["idle"] = False
        with self.assertRaisesRegex(ValueError, "idle"):
            bench_cpu.summary(bad)
        bad = result()
        bad["verify"]["rows"] = []
        with self.assertRaisesRegex(ValueError, "ML-DSA"):
            bench_cpu.summary(bad)

    def test_existing_result_fixture_is_a_valid_public_summary(self):
        fixture = Path(__file__).resolve().parents[1] / "bench/results/epyc-9354.json"
        got = bench_cpu.summary(json.loads(fixture.read_text()))
        self.assertTrue(got["verification"]["mldsa44"])
        self.assertTrue(got["verification"]["ed25519"])

    def test_run_uses_unique_result_removes_it_and_limits_cargo(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bench = root / "bench"
            (bench / "results").mkdir(parents=True)
            runner = bench / "run.py"
            runner.write_text("")
            toolchain = bench / "rust-toolchain.toml"
            toolchain.write_text("[toolchain]\nchannel = '1'\n")

            class Process:
                pid = os.getpid()
                returncode = 0

                def communicate(self, timeout=None):
                    path = bench / "results" / f"{calls[0][0][-1]}.json"
                    path.write_text(json.dumps(result()))
                    return "", ""

            calls = []

            def popen(*args, **kwargs):
                calls.append((args[0], kwargs))
                return Process()

            with (
                patch.object(bench_cpu, "BENCH", bench),
                patch.object(bench_cpu, "RUNNER", runner),
                patch.object(bench_cpu, "TOOLCHAIN", toolchain),
                patch.object(bench_cpu, "preflight"),
                patch.object(bench_cpu.subprocess, "Popen", side_effect=popen),
            ):
                got = bench_cpu.run(5)
            self.assertEqual(got["benchmark"], "agave-pq")
            self.assertEqual(calls[0][1]["env"]["CARGO_BUILD_JOBS"], "1")
            self.assertFalse(list((bench / "results").iterdir()))


if __name__ == "__main__":
    unittest.main()
