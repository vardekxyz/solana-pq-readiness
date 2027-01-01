"""Overlap a shell block with an independent action on the same Linux runner."""

import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def start(folder):
    script = sys.stdin.read()
    if not script.strip():
        raise ValueError("Missing shell commands")
    folder.mkdir(mode=0o700)  # never accept a result left by another invocation
    with (folder / "lock").open("xb") as lock, (folder / "log").open("xb") as log:
        # Acquire before forking. The child retains the lock until the result is written.
        fcntl.flock(lock, fcntl.LOCK_EX)
        if os.fork():
            return
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
        os.close(0)
        started = time.monotonic()
        result = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", script], stdin=subprocess.DEVNULL,
        )
        print(f"{folder.name} finished in {time.monotonic() - started:.2f}s", flush=True)
        (folder / "status").write_text(str(result.returncode))
        os._exit(0)


def finish(folder):
    with (folder / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        with (folder / "log").open("rb") as log:
            shutil.copyfileobj(log, sys.stdout.buffer)
        # Missing or malformed status (including a killed supervisor) must fail.
        if (folder / "status").read_text() != "0":
            raise SystemExit(f"{folder.name} failed")


if __name__ == "__main__":
    action, name = sys.argv[1:]
    if not name.isidentifier():
        raise ValueError("Expected a task name")
    {"start": start, "finish": finish}[action](Path(os.environ["RUNNER_TEMP"]) / f"ci-{name}")
