import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import verify_snapshot


class ArchivedReceiptTests(unittest.TestCase):
    def test_verify_every_archived_id(self):
        inventory = json.loads((Path(__file__).resolve().parents[1] /
                                "bench/edgenet-signatures.json").read_bytes())
        self.assertEqual(len(inventory), 12)
        with patch.object(verify_snapshot, "rpc", side_effect=[
            {"solana-core": "offline"}, *[{"meta": {"err": None}} for _ in inventory]
        ]) as rpc:
            verify_snapshot.verify_receipts()
        self.assertEqual([call.args[2][0] for call in rpc.call_args_list[1:]], sorted(inventory))

    def test_failed_execution_stops_verification(self):
        with patch.object(verify_snapshot, "rpc", side_effect=[
            {"solana-core": "offline"}, {"meta": {"err": "failed"}}
        ]), self.assertRaisesRegex(ValueError, "did not succeed"):
            verify_snapshot.verify_receipts()
