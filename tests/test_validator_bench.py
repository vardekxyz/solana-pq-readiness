import contextlib
import hashlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import validator_bench as lab


class RunnerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.out = self.root / "private"
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    def cli(self, *args):
        with (
            contextlib.redirect_stdout(self.stdout),
            contextlib.redirect_stderr(self.stderr),
        ):
            return lab.main([str(arg) for arg in args])

    def summary(self):
        return json.loads((self.out / "summary.json").read_text())

    def test_fixture_and_no_overwrite(self):
        self.assertEqual(self.cli("rehearse", "--output", self.out), 0)
        data = (self.out / "fixture-io.json").read_bytes()
        self.assertEqual(
            hashlib.sha256(data).hexdigest(), self.summary()["fixtureSha256"]
        )
        self.assertEqual(json.loads(data)["source"], "fixture")
        self.assertFalse(self.out.stat().st_mode & 0o077)
        self.assertEqual(self.cli("rehearse", "--output", self.out), 2)
        self.assertEqual(data, (self.out / "fixture-io.json").read_bytes())

    def test_plan_is_offline_and_private(self):
        with patch.object(lab, "preflight", side_effect=AssertionError):
            self.assertEqual(self.cli("plan", "--scratch", self.root, "--cpu"), 0)
        self.assertNotIn(str(self.root), self.stdout.getvalue())
        self.assertEqual(
            json.loads(self.stdout.getvalue())["phases"]["cpu"]["status"], "unchecked"
        )

    def test_refuse_ambiguous_jobs(self):
        for args in [
            [],
            ["--observe", "29", "--device", "ledger=test"],
            ["--observe", "100", "--device", "ledger=test", "--cpu"],
            ["--full"],
            ["--replay", self.root],
            ["--metrics", self.root],
            ["--device", "ledger=x", "--observe", "30", "--tbw", "nan"],
        ]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.cli("check", *args)

    def test_root_cannot_run(self):
        with (
            patch.object(lab.sys, "platform", "linux"),
            patch.object(os, "geteuid", return_value=0),
        ):
            self.assertEqual(
                self.cli("run", "--scratch", self.root, "--output", self.out), 2
            )
            self.assertFalse(self.out.exists())

    def test_os_raid_member_and_symlink_refused(self):
        raid = self.root / "md0"
        nvme = self.root / "nvme0n1"
        (nvme / "slaves").mkdir(parents=True)
        part = nvme / "nvme0n1p1"
        part.mkdir()
        (part / "partition").touch()
        (raid / "slaves").mkdir(parents=True)
        (raid / "slaves" / part.name).symlink_to(part)
        self.assertEqual(lab.backing(raid), {nvme.name})
        with (
            patch.object(lab, "block", side_effect=[part, raid]),
            self.assertRaisesRegex(ValueError, "OS volume"),
        ):
            lab.dedicated(self.root)
        link = self.root / "alias"
        link.symlink_to(self.root)
        with self.assertRaises(ValueError):
            lab.dedicated(link)

    def test_failed_checks_do_not_start_any_phase(self):
        with (
            patch.object(lab, "devices", return_value={"shared": "test"}),
            patch.object(lab.bench_storage, "preflight"),
            patch.object(lab.bench_cpu, "preflight", side_effect=ValueError("missing")),
            patch.object(lab.bench_storage, "run") as run,
        ):
            self.assertEqual(
                self.cli(
                    "run",
                    "--scratch",
                    self.root / "scratch",
                    "--cpu",
                    "--output",
                    self.out,
                ),
                2,
            )
            run.assert_not_called()
            self.assertFalse(self.out.exists())

    def test_observe_exports_only_aggregates(self):
        first = [0] * 11
        last = [1, 0, 2, 1, 1, 0, 8, 2, 0, 5, 8]
        with (
            patch.object(lab, "preflight", return_value={"ledger": "secretdevice"}),
            patch.object(lab.io, "read_stat", side_effect=[first, last]),
            patch.object(lab.time, "sleep"),
            patch.object(lab.time, "monotonic", side_effect=[10.0, 70.0]),
            patch.object(lab, "datetime") as dt,
        ):
            dt.now.side_effect = [
                lab.io.datetime.fromtimestamp(i, lab.UTC) for i in (0, 60)
            ]
            self.assertEqual(
                self.cli(
                    "run",
                    "--device",
                    "ledger=secretdevice",
                    "--observe",
                    "60",
                    "--hourly",
                    "3",
                    "--tbw",
                    "100",
                    "--output",
                    self.out,
                ),
                0,
                self.stderr.getvalue(),
            )
        entry = self.summary()["phases"]["observe"]
        self.assertEqual(entry["status"], "completed")
        self.assertAlmostEqual(entry["result"]["modeled"]["windowCost"], 0.05)
        report = (self.out / "observe-io.json").read_bytes()
        self.assertEqual(entry["ioSha256"], hashlib.sha256(report).hexdigest())
        self.assertNotIn(b"secretdevice", report)
        self.assertNotIn("secretdevice", self.stdout.getvalue())
        self.assertEqual(json.loads(report)["devices"][0]["writeBytes"], 4096)

    def test_outside_workload(self):
        with patch.object(lab, "devices", return_value={"shared": "test"}):
            self.assertEqual(
                self.cli("run", "--scratch", self.root, "--output", self.out), 2
            )
            self.assertIn("outside workload", self.stderr.getvalue())

    def test_checkpoint_survives_failure(self):
        with (
            patch.object(lab, "preflight", return_value={"shared": "test"}),
            patch.object(lab, "capture", return_value=({"ok": True}, lab.io.fixture())),
            patch.object(lab.bench_cpu, "run", side_effect=ValueError("private-path")),
        ):
            self.assertEqual(
                self.cli("run", "--cpu", "--scratch", self.root, "--output", self.out),
                2,
            )
        phases = self.summary()["phases"]
        self.assertEqual(phases["storage"]["status"], "completed")
        self.assertEqual(phases["cpu"]["status"], "failed")
        self.assertNotIn("private-path", str(phases))
