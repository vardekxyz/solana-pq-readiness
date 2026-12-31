import json
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch

from scripts import edgenet_observe as observer


LOCAL = "http://127.0.0.1:8899"
CLUSTER = observer.EDGENET_RPC


def fake_rpc(endpoint, method, params):
    if method == "getGenesisHash":
        return observer.EDGENET_GENESIS
    assert method == "getSlot" and params == [{"commitment": "processed"}]
    return 100 if endpoint == LOCAL else 103


def capture(**kwargs):
    options = dict(
        devices=["ledger=nvme0n1"], interval=1, samples=61,
        validator_rpc=LOCAL, cluster_rpc=CLUSTER, call=fake_rpc,
    )
    return observer.capture(**{**options, **kwargs})


def disk_result(command, **kwargs):
    counters = observer.validator_io.fixture()
    counters.update(source="linux", intervals=60)
    return subprocess.CompletedProcess(command, 0, json.dumps(counters), "")


class EdgenetObserveTest(unittest.TestCase):
    def test_local_endpoint_must_be_loopback(self):
        self.assertEqual(observer.validate_local_rpc(LOCAL), LOCAL)
        self.assertEqual(observer.validate_local_rpc("http://localhost:8899"), LOCAL)
        with self.assertRaisesRegex(ValueError, "loopback"):
            observer.validate_local_rpc("http://192.0.2.1:8899")

    def test_cluster_endpoint_is_pinned(self):
        self.assertEqual(observer.validate_cluster_rpc("https://edgenet.solana.com"), observer.EDGENET_RPC)
        with self.assertRaisesRegex(ValueError, "cluster-rpc"):
            observer.validate_cluster_rpc("https://example.com")
        with self.assertRaisesRegex(ValueError, "cluster-rpc"):
            observer.validate_cluster_rpc("https://edgenet.solana.com:8443")

    def test_endpoints_reject_credentials_and_arbitrary_local_port(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            observer.validate_local_rpc("http://user:pass@127.0.0.1:8899")
        with self.assertRaisesRegex(ValueError, "loopback"):
            observer.validate_local_rpc("http://127.0.0.1:4444")

    def test_genesis_requires_both_endpoints(self):
        def call(endpoint, method, params):
            return observer.EDGENET_GENESIS if endpoint == "local" else "wrong"
        with self.assertRaisesRegex(ValueError, "genesis"):
            observer.verify_genesis("local", "cluster", call)

    def test_capture_is_bounded_and_reports_slots(self):
        def runner(command, **kwargs):
            self.assertIn("--metrics", command)
            self.assertEqual(kwargs["timeout"], 70)
            metrics = Path(command[command.index("--metrics") + 1])
            observer.validator_io.read_sidecar(metrics, datetime.now(UTC), 2)
            return disk_result(command)

        call = Mock(side_effect=fake_rpc)
        report = capture(call=call, run=runner)
        self.assertNotIn("nvme0n1", json.dumps(report))
        self.assertNotIn(LOCAL, json.dumps(report))
        self.assertEqual(
            [c.args[0] for c in call.call_args_list if c.args[1] == "getGenesisHash"],
            [LOCAL, CLUSTER, LOCAL, CLUSTER],
        )
        self.assertEqual(report["genesis"], observer.EDGENET_GENESIS)
        self.assertEqual(report["validatorRpc"], "loopback")
        self.assertEqual(report["slotSamples"][0]["slotLag"], 3)

    def test_capture_rejects_long_duration(self):
        with self.assertRaisesRegex(ValueError, "60-900"):
            capture(interval=10, samples=100, run=disk_result)

    def test_worker_error_is_returned(self):
        def call(endpoint, method, params):
            if method == "getGenesisHash":
                return observer.EDGENET_GENESIS
            raise ValueError("slot unavailable")
        with self.assertRaisesRegex(ValueError, "slot unavailable"):
            capture(call=call, run=disk_result)

    def test_rejects_bad_options_before_rpc_or_collector(self):
        for options in [
            {"devices": []}, {"devices": ["ledger=disk", "accounts=disk"]},
            {"devices": ["ledger=a", "ledger=b"]}, {"interval": float("nan")},
            {"samples": 1}, {"samples": 60}, {"samples": 902},
            {"validator_rpc": "http://@127.0.0.1:8899"},
            {"cluster_rpc": CLUSTER + "?token=private"},
        ]:
            with self.subTest(options=options):
                call, run = Mock(), Mock()
                with self.assertRaises(ValueError):
                    capture(**options, call=call, run=run)
                call.assert_not_called()
                run.assert_not_called()

    def test_rpc_rejects_unexpected_envelopes_and_large_responses(self):
        with patch.object(observer, "build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.geturl.return_value = LOCAL
            for body in [
                b'{"id":1,"result":3}',
                b'{"id":true,"jsonrpc":"2.0","result":3}',
                b'{"id":1,"jsonrpc":"2.0","result":3,"error":null}',
                b' ' * (observer.MAX_RESPONSE_BYTES + 1),
            ]:
                response.read.return_value = body
                with self.assertRaises(ValueError):
                    observer.rpc(LOCAL, "getSlot")
                response.read.assert_called_with(observer.MAX_RESPONSE_BYTES + 1)
            response.read.return_value = b'{"id":1,"jsonrpc":"2.0","result":3}'
            self.assertEqual(observer.rpc(LOCAL, "getSlot"), 3)
            response.geturl.return_value = CLUSTER
            with self.assertRaisesRegex(ValueError, "redirect"):
                observer.rpc(LOCAL, "getSlot")

    def test_negative_lag_is_unknown_and_invalid_slot_is_rejected(self):
        def call(endpoint, method, params):
            if method == "getSlot" and endpoint == LOCAL:
                return 104
            return fake_rpc(endpoint, method, params)
        self.assertIsNone(capture(call=call, run=disk_result)["slotSamples"][0]["slotLag"])
        for value in [False, -1, 2**64]:
            with self.assertRaisesRegex(ValueError, "getSlot"):
                observer.slot(LOCAL, Mock(return_value=value))

    def test_rejects_cluster_change_at_end(self):
        changed = False
        def call(endpoint, method, params):
            if method == "getGenesisHash" and changed:
                return "new genesis"
            return fake_rpc(endpoint, method, params)

        def runner(command, **kwargs):
            nonlocal changed
            changed = True
            return disk_result(command)

        with self.assertRaisesRegex(ValueError, "genesis"):
            capture(call=call, run=runner)

    def test_partial_or_failed_capture_does_not_expose_device(self):
        for result, message in [
            (subprocess.CompletedProcess([], 1, "", "/sys/block/private-name"), "capture failed"),
            (subprocess.CompletedProcess([], 0, json.dumps(observer.validator_io.fixture()), ""), "inconsistent"),
            (subprocess.TimeoutExpired("private-name", 70), "time budget"),
        ]:
            runner = Mock(side_effect=result) if isinstance(result, Exception) else Mock(return_value=result)
            with self.assertRaisesRegex(ValueError, message) as caught:
                capture(run=runner)
            self.assertNotIn("private-name", str(caught.exception))

    def test_new_output_cannot_replace_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            output.write_text("existing")
            with self.assertRaisesRegex(ValueError, "already exists"):
                observer.atomic_json(output, {"new": True}, replace=False)
            self.assertEqual(output.read_text(), "existing")
            with patch.object(observer, "capture") as capture_mock, patch("sys.stderr"):
                self.assertEqual(observer.main(["--device", "ledger=disk", "--output", str(output)]), 2)
                capture_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
