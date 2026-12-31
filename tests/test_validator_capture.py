"""Exercise both aligned snapshots through the complete read-only CLI."""

import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from scripts import validator_io as collector


class CaptureTest(unittest.TestCase):
    def test_device_isolation_and_exporter_alignment(self):
        start = datetime(2026, 12, 27, tzinfo=UTC)
        end = start + timedelta(seconds=10)

        def snapshot(when, n):
            return json.dumps(
                {
                    "capturedAt": when.isoformat(),
                    "processedSlots": 2 * n,
                    "replaySlot": 30 + n,
                    "clusterSlot": 34 + n,
                    "ingestedBytes": 100 * n,
                    "logicalLedgerBytes": 512 * n,
                    "compactionReadBytes": 700 * n,
                    "compactionWriteBytes": 300 * n,
                    "accountsWritten": 5 * n,
                    "accountsRead": 40 * n,
                    "stallSeconds": 0.1 * n,
                    "snapshotRestoreSeconds": 2 * n,
                    "catchupSeconds": 4 * n,
                    "histogramFormat": "disjoint",
                    "writeLatencyHistogramMs": {
                        "private-ledger": {"1": 90 * n, "4": 10 * n}
                    },
                }
            )

        def stat(sectors):
            return [0, 0, 0, 0, 100 * sectors, 0, sectors, sectors, 0, 0, 0]

        output = io.StringIO()
        with (
            patch.object(collector, "datetime", wraps=datetime) as clock,
            patch.object(collector.time, "monotonic", side_effect=[0, 1, 10, 10]),
            patch.object(collector.time, "sleep"),
            patch.object(
                collector,
                "read_stat",
                side_effect=[stat(0), stat(0), stat(1), stat(5), stat(2), stat(50)],
            ),
            patch.object(
                collector.Path,
                "read_text",
                side_effect=[snapshot(start, 1), snapshot(end, 2)],
            ),
            redirect_stdout(output),
        ):
            clock.now.side_effect = [start, end]
            self.assertEqual(
                collector.main(
                    [
                        "--device",
                        "ledger=private-ledger",
                        "--device",
                        "accounts=private-accounts",
                        "--samples",
                        "3",
                        "--interval",
                        "5",
                        "--metrics",
                        "private-input.json",
                    ]
                ),
                0,
            )
        self.assertNotIn("private", output.getvalue())
        report = json.loads(output.getvalue())
        self.assertEqual(report["devices"][0]["peakWriteMBps"], 0.000512)
        self.assertEqual(report["devices"][0]["p99OperationWriteMs"], 4)
        self.assertIsNone(report["devices"][1]["p99OperationWriteMs"])
        expected = {
            "writeAmplification": 2,
            "bytesPerSlot": 512,
            "slotsPerSecond": 0.2,
            "slotLag": 4,
            "compactionAmplification": 3,
            "accountsReadPerSecond": 4,
            "accountsWrittenPerSecond": 0.5,
            "snapshotRestoreSeconds": 2,
            "catchupSeconds": 4,
        }
        for key, value in expected.items():
            self.assertEqual(report["metrics"][key], value, key)
