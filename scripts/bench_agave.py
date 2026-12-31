"""Private offline Agave replay helper used by the Infrastructure Lab runner."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO

MARKER = ".solpq-bench-disposable"
MARKER_CONTENT = "solpq-infra-lab-v1\n"
TOOL = "agave-ledger-tool"
VERSION = re.compile(
    rb"\b(?:agave|solana)-ledger-tool\s+v?(\d+\.\d+\.\d+)\b",
    re.IGNORECASE,
)
FULL_SNAPSHOT = re.compile(r"^snapshot-\d+-[A-Za-z0-9]+\.tar\.(?:zst|bz2|gz|lz4)$")


def fail(message: str) -> None:
    raise ValueError(message)


def _directory(path: Path, label: str) -> Path:
    if path.is_symlink():
        fail(f"{label} must not be a symlink")
    resolved = path.expanduser().resolve(strict=True)
    if not resolved.is_dir() or resolved == Path(resolved.anchor):
        fail(f"{label} must be a non-root directory")
    marker = resolved / MARKER
    if (
        marker.is_symlink()
        or not marker.is_file()
        or marker.read_text(encoding="utf-8") != MARKER_CONTENT
    ):
        fail(f"{label} is missing the disposable marker")
    return resolved


def _walk_safe(root: Path, label: str) -> None:
    def unreadable(error):
        raise error

    device = root.stat().st_dev
    for directory, names, files in os.walk(root, followlinks=False, onerror=unreadable):
        current = Path(directory)
        if current.stat().st_dev != device:
            fail(f"{label} contains a nested mount")
        for name in [*names, *files]:
            entry = current / name
            stat = entry.lstat()
            if stat.st_dev != device:
                fail(f"{label} contains a nested mount")
            if entry.is_symlink():
                fail(f"{label} contains a symlink")
            if entry.is_file() and stat.st_nlink != 1:
                fail(f"{label} contains a hardlinked file")
            if not entry.is_dir() and not entry.is_file():
                fail(f"{label} contains an unsupported file type")


def _layout(replay: Path, accounts: Path) -> tuple[Path, Path]:
    replay_path = _directory(replay, "replay")
    accounts_path = _directory(accounts, "accounts")
    if (
        replay_path == accounts_path
        or replay_path in accounts_path.parents
        or accounts_path in replay_path.parents
    ):
        fail("replay and accounts must be separate directories")
    _walk_safe(replay_path, "replay")
    _walk_safe(accounts_path, "accounts")
    ledger, snapshots, work = (
        replay_path / "ledger",
        replay_path / "snapshots",
        accounts_path / "work",
    )
    if (
        not ledger.is_dir()
        or not (ledger / "genesis.bin").is_file()
        or not (ledger / "rocksdb" / "CURRENT").is_file()
    ):
        fail("replay requires ledger/genesis.bin and ledger/rocksdb/CURRENT")
    if not snapshots.is_dir() or not any(
        FULL_SNAPSHOT.fullmatch(path.name)
        for path in snapshots.iterdir()
        if path.is_file()
    ):
        fail("replay requires one full snapshot archive")
    if not work.is_dir() or any(work.iterdir()):
        fail("accounts/work must be an empty disposable directory")
    return replay_path, work


def preflight(replay: Path, accounts: Path) -> dict[str, Any]:
    _layout(replay, accounts)
    tool = shutil.which(TOOL)
    if tool is None:
        fail("agave-ledger-tool is not on PATH")
    for args, flags in (
        ([], (b"--output", b"json-compact")),
        (["verify"], (b"--accounts", b"--snapshots", b"--print-bank-hash")),
    ):
        help_text = subprocess.run(
            [tool, *args, "--help"], capture_output=True, timeout=15, check=False
        )
        if help_text.returncode or not all(
            flag in help_text.stdout + help_text.stderr for flag in flags
        ):
            fail("ledger tool lacks required compact JSON or replay options")
    version = _version(tool)
    if not version:
        fail("missing or unrecognized ledger tool version")
    return {
        "ready": True,
        "tool": TOOL,
        "layout": "staged-disposable-v2",
        "version": version,
    }


def _version(tool: str) -> str | None:
    result = subprocess.run(
        [tool, "--version"], capture_output=True, check=False, timeout=15
    )
    match = (
        VERSION.search((result.stdout + result.stderr)[:8192])
        if result.returncode == 0
        else None
    )
    return match.group(1).decode("ascii") if match else None


def _read(stream: BinaryIO, output: bytearray | None) -> None:
    with stream:
        while chunk := stream.read(8192):
            if output is not None and len(output) < 65536:
                output.extend(chunk[: 65536 - len(output)])


def _stop(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def run(replay: Path, accounts: Path, timeout_seconds: int = 7200) -> dict[str, Any]:
    """Replay staged data. Parent runner supplies device telemetry and publishes it."""
    if (
        not isinstance(timeout_seconds, int)
        or isinstance(timeout_seconds, bool)
        or not 1 <= timeout_seconds <= 28_800
    ):
        fail("timeout_seconds must be an integer between 1 and 28800")
    ready = preflight(replay, accounts)
    replay_path, work = replay.resolve(), accounts.resolve() / "work"
    tool = shutil.which(TOOL)
    assert tool is not None
    command = [
        tool,
        "--ledger",
        str(replay_path / "ledger"),
        "--output",
        "json-compact",
        "verify",
        "--snapshots",
        str(replay_path / "snapshots"),
        "--accounts",
        str(work),
        "--print-bank-hash",
    ]
    started = time.monotonic()
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True
    )
    stdout = bytearray()
    readers = [
        threading.Thread(target=_read, args=(process.stdout, stdout), daemon=True),
        threading.Thread(target=_read, args=(process.stderr, None), daemon=True),
    ]
    for reader in readers:
        reader.start()
    try:
        process.wait(timeout=timeout_seconds)
    except KeyboardInterrupt:
        _stop(process)
        raise
    except subprocess.TimeoutExpired:
        _stop(process)
        fail("agave ledger replay timed out")
    finally:
        for reader in readers:
            reader.join(timeout=1)
    elapsed = round(time.monotonic() - started, 3)
    if process.returncode != 0:
        fail(f"agave ledger replay failed with exit status {process.returncode}")
    try:
        parsed = json.loads(bytes(stdout).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        parsed = None
    slot = (
        parsed.get("slot")
        if isinstance(parsed, dict)
        and type(parsed.get("slot")) is int
        and isinstance(parsed.get("hash"), str)
        and re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", parsed["hash"])
        and parsed["slot"] >= 0
        else None
    )
    if slot is None:
        fail("agave ledger replay completed without final JSON slot evidence")
    return {
        "schemaVersion": 1,
        "kind": "solpq-agave-replay",
        "status": "completed",
        "tool": ready["tool"],
        "toolVersion": ready["version"],
        "durationSeconds": elapsed,
        "verifiedSlot": slot,
        "bankHashEvidence": slot is not None,
    }
