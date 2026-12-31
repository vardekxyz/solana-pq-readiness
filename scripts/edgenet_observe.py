#!/usr/bin/env python3
"""Capture bounded Edgenet validator host telemetry without submitting transactions.

The validator endpoint must be loopback-only.  The observer verifies the fixed
Edgenet genesis hash at both endpoints, samples local and public processed slots,
and delegates block-device collection to ``validator_io.py``.  It reads only
``getGenesisHash`` and ``getSlot``.  It never creates a keypair, launches a node,
or calls a transaction RPC method.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from http.client import HTTPException
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

try:
    from scripts import validator_io
except ModuleNotFoundError:  # Direct invocation keeps only scripts/ on sys.path.
    import validator_io

EDGENET_RPC = "https://edgenet.solana.com"
EDGENET_GENESIS = "AE5oKD8UMTERYvmqBFaUepp6YFXUHzaeZfsxm4swKqFC"
MAX_CAPTURE_SECONDS = 900
MIN_CAPTURE_SECONDS = 60
SLOT_SAMPLE_SECONDS = 1.0
MAX_RESPONSE_BYTES = 4096
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


def fail(message: str) -> None:
    raise ValueError(message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def validate_local_rpc(endpoint: str) -> str:
    parsed = urlparse(endpoint)
    try:
        port = parsed.port
    except ValueError:
        fail("--validator-rpc has an invalid port")
    if (
        parsed.scheme != "http"
        or parsed.hostname not in LOCAL_HOSTS
        or parsed.username is not None
        or parsed.password is not None
        or port != 8899
    ):
        fail("--validator-rpc must be an unauthenticated loopback http URL")
    if parsed.path not in {"", "/"} or "?" in endpoint or "#" in endpoint:
        fail("--validator-rpc must not include a query or fragment")
    # Avoid DNS resolution for the localhost alias.
    return "http://127.0.0.1:8899" if parsed.hostname == "localhost" else endpoint


def validate_cluster_rpc(endpoint: str) -> str:
    parsed = urlparse(endpoint)
    try:
        port = parsed.port
    except ValueError:
        fail("--cluster-rpc has an invalid port")
    if (
        parsed.scheme != "https"
        or parsed.hostname != "edgenet.solana.com"
        or parsed.username is not None
        or parsed.password is not None
        or port not in {None, 443}
    ):
        fail("--cluster-rpc must be https://edgenet.solana.com")
    if parsed.path not in {"", "/"} or "?" in endpoint or "#" in endpoint:
        fail("--cluster-rpc must not include a path, query, or fragment")
    return endpoint.rstrip("/")


def rpc(endpoint: str, method: str, params: list[Any] | None = None) -> Any:
    if method not in {"getGenesisHash", "getSlot"}:
        fail("unsupported observer method")
    request = Request(
        endpoint,
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    try:
        opener = build_opener(ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=10) as response:  # nosec B310: endpoints are validated
            if response.geturl() != endpoint:
                fail(f"{method} RPC redirect refused")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                fail(f"{method} RPC response too large")
            body = json.loads(raw)
    except (OSError, HTTPException, UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        fail(f"{method} RPC request failed")
    if (
        not isinstance(body, dict)
        or body.get("jsonrpc") != "2.0"
        or type(body.get("id")) is not int
        or body["id"] != 1
        or "error" in body
        or "result" not in body
    ):
        fail(f"invalid {method} RPC response")
    return body["result"]


Rpc = Callable[[str, str, list[Any] | None], Any]


def slot(endpoint: str, call: Rpc = rpc) -> int:
    value = call(endpoint, "getSlot", [{"commitment": "processed"}])
    if type(value) is not int or not 0 <= value < 2**64:
        fail("getSlot result must be an unsigned 64-bit integer")
    return value


def verify_genesis(local_rpc: str, cluster_rpc: str, call: Rpc = rpc) -> str:
    local = call(local_rpc, "getGenesisHash", None)
    cluster = call(cluster_rpc, "getGenesisHash", None)
    if local != EDGENET_GENESIS or cluster != EDGENET_GENESIS:
        fail("endpoint genesis does not match the pinned Edgenet genesis")
    return EDGENET_GENESIS


def atomic_json(path: Path, value: dict[str, Any], *, replace: bool = True) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".next", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w") as handle:
            json.dump(value, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            temporary.replace(path)
        else:
            try:
                os.link(temporary, path)
            except FileExistsError:
                fail("--output already exists")
    finally:
        temporary.unlink(missing_ok=True)


def capture(
    *,
    devices: list[str],
    interval: float,
    samples: int,
    validator_rpc: str,
    cluster_rpc: str,
    call: Rpc = rpc,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    if type(samples) is not int or not 2 <= samples <= MAX_CAPTURE_SECONDS + 1:
        fail("capture requires 2–901 samples")
    expected = interval * (samples - 1)
    if (
        not math.isfinite(interval)
        or interval < SLOT_SAMPLE_SECONDS
        or samples < 2
        or expected < MIN_CAPTURE_SECONDS
        or expected > MAX_CAPTURE_SECONDS
    ):
        fail(
            f"capture interval must be at least {SLOT_SAMPLE_SECONDS:g} second and run "
            f"for {MIN_CAPTURE_SECONDS}-{MAX_CAPTURE_SECONDS} seconds"
        )
    validator_rpc = validate_local_rpc(validator_rpc)
    cluster_rpc = validate_cluster_rpc(cluster_rpc)
    mappings = [validator_io.parse_device(value) for value in devices]
    if not mappings:
        fail("supply at least one --device mapping")
    roles, names = zip(*mappings)
    if len(set(roles)) != len(roles) or len(set(names)) != len(names):
        fail("each role and each device must be mapped exactly once")
    genesis = verify_genesis(validator_rpc, cluster_rpc, call)
    stop = threading.Event()
    worker_errors: list[BaseException] = []
    slot_samples: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="solpq-edgenet-") as temporary:
        sidecar = Path(temporary) / "counters.json"

        def observe() -> None:
            try:
                while not stop.is_set():
                    local, cluster = slot(validator_rpc, call), slot(cluster_rpc, call)
                    if stop.is_set():
                        return
                    item = {"capturedAt": now(), "replaySlot": local, "clusterSlot": cluster}
                    slot_samples.append({**item, "slotLag": cluster - local if cluster >= local else None})
                    atomic_json(sidecar, item)
                    stop.wait(SLOT_SAMPLE_SECONDS)
            except BaseException as error:  # returned to the foreground caller below
                worker_errors.append(error)
                stop.set()

        worker = threading.Thread(target=observe, daemon=True)
        command = [sys.executable, str(Path(__file__).with_name("validator_io.py"))]
        for device in devices:
            command.extend(["--device", device])
        command.extend(["--interval", str(interval), "--samples", str(samples), "--metrics", str(sidecar)])
        worker.start()
        try:
            deadline = time.monotonic() + min(2.0, expected * 0.02)
            while not sidecar.exists():
                if worker_errors:
                    raise worker_errors[0]
                if time.monotonic() > deadline:
                    fail("observer did not obtain an initial slot sample")
                time.sleep(0.01)
            result = run(
                command, text=True, capture_output=True, check=False, timeout=expected + 10
            )
        except subprocess.TimeoutExpired:
            fail("validator_io exceeded the capture time budget")
        finally:
            stop.set()
            worker.join(timeout=22)
        if worker.is_alive():
            fail("slot observer did not stop")
        if worker_errors:
            raise worker_errors[0]
        if result.returncode:
            # Collector stderr may contain a private device name or local path.
            fail("validator_io capture failed; check device mappings and sample alignment")
        disk = json.loads(result.stdout)
        if (
            not isinstance(disk, dict)
            or disk.get("kind") != "solpq-validator-io"
            or disk.get("source") != "linux"
            or disk.get("intervals") != samples - 1
            or not isinstance(disk.get("devices"), list)
            or [d.get("role") if isinstance(d, dict) else None for d in disk["devices"]] != list(roles)
        ):
            fail("validator_io returned an inconsistent capture")
    verify_genesis(validator_rpc, cluster_rpc, call)
    return {
        "schemaVersion": 1,
        "kind": "solpq-edgenet-host-observation",
        "scope": "read-only local validator telemetry and public Edgenet slots; no transactions submitted",
        "genesis": genesis,
        "validatorRpc": "loopback",
        "clusterRpc": EDGENET_RPC,
        "disk": disk,
        "slotSamples": slot_samples,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--device", action="append", default=[], help="role=device, repeated")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--samples", type=int, default=300)
    parser.add_argument("--validator-rpc", default="http://127.0.0.1:8899")
    parser.add_argument("--cluster-rpc", default=EDGENET_RPC)
    parser.add_argument("--output", type=Path, help="write JSON atomically to this new path")
    args = parser.parse_args(argv)
    try:
        if args.output and os.path.lexists(args.output):
            fail("--output already exists")
        report = capture(
            devices=args.device, interval=args.interval, samples=args.samples,
            validator_rpc=args.validator_rpc, cluster_rpc=args.cluster_rpc,
        )
        if args.output:
            atomic_json(args.output, report, replace=False)
        else:
            sys.stdout.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")
        return 0
    except OSError:
        print("edgenet_observe: local I/O failed", file=sys.stderr)
        return 2
    except ValueError as error:
        print(f"edgenet_observe: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
