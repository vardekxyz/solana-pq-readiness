import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import bench_storage as storage


def completed(args, stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess(args, code, stdout, stderr)


class StorageBenchTest(unittest.TestCase):
    def test_preflight_requires_fixed_fio_and_space(self):
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(storage, "FIO", Path("/missing")),
            self.assertRaisesRegex(ValueError, "fio must"),
        ):
            storage.preflight(Path(work), False)

    @patch.object(storage.shutil, "disk_usage")
    @patch.object(storage.subprocess, "run")
    def test_run_reduces_fio_to_safe_aggregates(self, runner, usage):
        usage.return_value = type("Usage", (), {"free": 10**12})()

        def fake_runner(command, **_kwargs):
            if command[-1] == "--version":
                return completed(command, "fio-3.36")
            count = int(
                next(
                    item.split("=", 1)[1]
                    for item in command
                    if item.startswith("--io_size=")
                )
            )
            payload = json.dumps(
                {
                    "jobs": [
                        {
                            "error": 0,
                            "write": {
                                "io_bytes": count,
                                "iops": 3.9,
                                "bw_bytes": 4000,
                                "clat_ns": {
                                    "percentile": {"95.000000": 5, "99.000000": 7}
                                },
                            },
                            "read": {
                                "io_bytes": count,
                                "iops": 4.1,
                                "bw_bytes": 4100,
                                "clat_ns": {
                                    "percentile": {"95.000000": 6, "99.000000": 8}
                                },
                            },
                        }
                    ]
                }
            )
            return completed(command, payload)

        runner.side_effect = fake_runner
        with tempfile.TemporaryDirectory() as work:
            fio = Path(work) / "fio"
            fio.write_text("fixture")
            fio.chmod(0o700)
            with patch.object(storage, "FIO", fio):
                report = storage.run(Path(work), False)
                full = storage.run(Path(work), True)
        self.assertEqual(len(full["measurements"]), 18)
        for payload, mib in [(report, 168), (full, 4032)]:
            writes = sum(
                row["bytes"]
                for row in payload["measurements"]
                if "write" in row["mode"]
            )
            self.assertEqual(writes, mib * 1024**2)
        self.assertEqual(
            [
                row["blockSize"]
                for row in full["measurements"]
                if row["name"].startswith("pq-")
            ],
            [8192, 12288, 12288, 8192, 8192, 12288],
        )
        self.assertEqual(report["kind"], "solpq-storage-benchmark")
        self.assertEqual(len(report["measurements"]), 6)
        self.assertEqual(report["measurements"][0]["p99Ns"], 7)
        self.assertNotIn("filename", json.dumps(report))
        self.assertEqual(runner.call_count, 26)
        command = runner.call_args_list[1].args[0]
        self.assertIn("--filename=payload.bin", command)
        self.assertIn("--thread=1", command)
        self.assertEqual(runner.call_args_list[1].kwargs["cwd"].parent, Path(work))

    def test_profiles_keep_equal_pq_record_counts(self):
        eight, twelve = storage._profiles(False)[-2:]
        self.assertEqual(eight["io"] // eight["bs"], twelve["io"] // twelve["bs"])

    def test_summary_rejects_short_workload_and_missing_percentiles(self):
        profile = storage._profiles(False)[0]
        with self.assertRaisesRegex(ValueError, "short"):
            storage._summary(
                profile, {"jobs": [{"error": 0, "write": {"io_bytes": 1}}]}
            )
