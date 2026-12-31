import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import bench_agave


class AgaveReplayTest(unittest.TestCase):
    def stage(self, root: Path):
        replay, accounts = root / "replay", root / "accounts"
        for path in (replay, accounts):
            path.mkdir()
            (path / bench_agave.MARKER).write_text(bench_agave.MARKER_CONTENT)
        (replay / "ledger" / "rocksdb").mkdir(parents=True)
        (replay / "ledger" / "genesis.bin").write_bytes(b"genesis")
        (replay / "ledger" / "rocksdb" / "CURRENT").write_text("CURRENT")
        (replay / "snapshots").mkdir()
        (replay / "snapshots" / "snapshot-1-hash.tar.zst").write_bytes(b"snapshot")
        (accounts / "work").mkdir()
        return replay, accounts

    def tool(self, root, output):
        tool = root / bench_agave.TOOL
        tool.write_text(
            """#!/bin/sh
case "$1" in
--version) echo 'agave-ledger-tool 3.1.0' ;;
--help) echo '--output json-compact' ;;
verify) echo '--accounts --snapshots --print-bank-hash' ;;
--ledger) echo 'private log' >&2
          echo '"""
            + output
            + """' ;;
*) exit 1 ;;
esac
"""
        )
        tool.chmod(0o700)
        return patch.object(bench_agave.shutil, "which", return_value=str(tool))

    def test_preflight_requires_disposable_staged_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            replay, accounts = self.stage(Path(directory))
            with self.tool(Path(directory), "{}"):
                result = bench_agave.preflight(replay, accounts)
            self.assertEqual(result["layout"], "staged-disposable-v2")
            (accounts / "work" / "used").write_text("used")
            with self.assertRaisesRegex(ValueError, "empty disposable"):
                bench_agave.preflight(replay, accounts)

    def test_preflight_refuses_unidentified_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            replay, accounts = self.stage(Path(directory))
            with (
                self.tool(Path(directory), "{}"),
                self.assertRaisesRegex(ValueError, "tool version"),
            ):
                tool = Path(directory) / bench_agave.TOOL
                tool.write_text(tool.read_text().replace("3.1.0", "unknown"))
                bench_agave.preflight(replay, accounts)

    def test_rejects_hardlinked_input(self):
        with tempfile.TemporaryDirectory() as directory:
            replay, accounts = self.stage(Path(directory))
            os.link(replay / "ledger" / "genesis.bin", replay / "ledger" / "copy")
            with self.assertRaisesRegex(ValueError, "hardlinked"):
                bench_agave.preflight(replay, accounts)

    def test_run_exposes_no_staged_paths_or_output(self):
        with tempfile.TemporaryDirectory() as directory:
            replay, accounts = self.stage(Path(directory))
            with self.tool(
                Path(directory), '{"slot":42,"hash":"11111111111111111111111111111111"}'
            ):
                result = bench_agave.run(replay, accounts, timeout_seconds=2)
            self.assertEqual(result["toolVersion"], "3.1.0")
            with (
                self.tool(Path(directory), '{"slot":42}'),
                self.assertRaisesRegex(ValueError, "final JSON"),
            ):
                bench_agave.run(replay, accounts, timeout_seconds=2)
            self.assertEqual(result["verifiedSlot"], 42)
            self.assertNotIn("path", str(result).lower())
            self.assertNotIn("secret", str(result))

    def test_invalid_timeout_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "timeout_seconds"):
            bench_agave.run(Path("."), Path("."), timeout_seconds=0)
