"""Bound the lifetime of a probe, including shell-launched build tools."""

import os
import signal
import subprocess


def run_bounded(command, *, cwd, timeout, label):
    with subprocess.Popen(
        command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, start_new_session=os.name == "posix",
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Killing only the shell can leave a compiler holding the pipes open.
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
            raise ValueError(f"{label} timed out after {timeout} seconds") from None
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
