"""Fixed diagnostics for the inert fixture only. Never imported by production."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import resource
import select
import signal
import socket
import subprocess
import sys

from verification import source

CHECKS = ("identity", "mapping", "capabilities", "environment", "network", "inputs", "scratch")
STAGES = ("preflight", "traversal", "pq", "scopes")
SIGNALS = {getattr(signal, "SIG" + name): "signal-" + name.lower()
           for name in ("ABRT", "BUS", "FPE", "ILL", "KILL", "SEGV", "SYS", "TERM", "TRAP", "XCPU", "XFSZ")}
REASONS = ("missing", "access", "launch", "timeout", "exit", "signal-other", *SIGNALS.values(), "empty",
           "malformed", "comparison", "io", "unexpected")
PASSED = tuple(f"{key} pass" for key in CHECKS)
SUCCESS = ("scoreboard pass", "constellation pass")
LABELS = set(PASSED + SUCCESS) | {f"{key} fail" for key in CHECKS} | {
    f"{index} {stage} {reason}" for index in ("scoreboard", "constellation")
    for stage in STAGES for reason in REASONS
}


LABELS.update(("output empty", "output partial", "output limit", "output unknown",
               "scratch-space available", "scratch-space exhausted", "scratch-space unknown",
               "children-rss below-2g", "children-rss at-least-2g", "children-rss unknown"))


# Only the first trusted, inert traversal. These describe stderr clues,
# never a diagnosis inferred from the signal or resident memory alone.
ABORT_CLUES = (
    ("thread-memory", (b"pthread_create", b"cannot allocate memory")),
    ("thread", (b"pthread_create",)),
    ("thread", (b"failed to create thread",)),
    ("thread", (b"thread constructor failed",)),
    ("mapping", (b"mmap",)),
    ("mapping", (b"failed to reserve",)),
    ("mapping", (b"address space",)),
    ("stack", (b"stack overflow",)),
    ("assertion", (b"assertion", b"failed")),
    ("assertion", (b"assertion violation",)),
    ("allocator", (b"double free",)),
    ("allocator", (b"corrupted size",)),
    ("allocation", (b"bad_alloc",)),
    ("allocation", (b"out of memory",)),
    ("allocation", (b"cannot allocate memory",)),
    ("resource", (b"resource temporarily unavailable",)),
    ("runtime", (b"std::",)),
    ("runtime", (b"lean runtime",)),
    ("panic", (b"panic",)),
)
LABELS.update("scoreboard traversal signal-abrt-" + key for key in
              ("silent", "other", "unavailable", *(key for key, _ in ABORT_CLUES)))


def abort_clue(fd):
    try:
        prefix = os.read(fd, 4096).lower()
    except OSError:
        return "unavailable"
    if not prefix:
        return "silent"
    return next((key for key, tokens in ABORT_CLUES if all(t in prefix for t in tokens)), "other")


@contextlib.contextmanager
def diagnostic_pipe(enabled):
    if not enabled:
        yield None, subprocess.DEVNULL
        return
    # Neither a verbose child nor an inherited writer can block the test.
    # No disk file, raw log, or subprocess exception payload.
    reader, writer = os.pipe()
    try:
        with os.fdopen(writer, "wb", buffering=0) as stream:
            os.set_blocking(reader, False)
            os.set_blocking(writer, False)
            yield reader, stream
    finally:
        os.close(reader)


def report(label):
    if label not in LABELS:
        raise ValueError("invalid fixture label")
    print("INERT " + label, file=sys.stderr, flush=True)


def isolation(root, uid, gid, net):
    proc = Path("/proc/self")

    def mapping(kind, owner):
        # A self map names the immediate parent, which may itself be
        # namespaced. Only the bound runner can check the outer endpoint.
        # Require one complete extent and exclude the reserved (uid_t)-1.
        row = re.fullmatch(r"[ \t]*65534[ \t]+(0|[1-9][0-9]{0,9})[ \t]+1[ \t]*\n?",
                           (proc / kind).read_text())
        return owner > 0 and row is not None and int(row[1]) < 2**32 - 1

    def capabilities():
        fields = dict(line.split(":", 1) for line in (proc / "status").read_text().splitlines() if ":" in line)
        return all(int(fields[k], 16) == 0 for k in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"))

    def environment():
        allowed = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "PWD": "/app", "LC_CTYPE": "C.UTF-8"}
        return {"PATH", "HOME"} <= os.environ.keys() and all(allowed.get(k) == v for k, v in os.environ.items())

    def scratch():
        fs = os.statvfs(root)
        return (root.parent == Path("/tmp") and 0 < fs.f_blocks * fs.f_frsize <= 1024**3
                and resource.getrlimit(resource.RLIMIT_AS) == (3 * 1024**3,) * 2
                and resource.getrlimit(resource.RLIMIT_FSIZE) == (256 * 1024**2,) * 2)

    checks = (
        lambda: os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 65534,
        lambda: mapping("uid_map", uid) and mapping("gid_map", gid),
        capabilities, environment,
        lambda: (proc / "ns/net").stat().st_ino != net and {n for _, n in socket.if_nameindex()} == {"lo"},
        lambda: all(os.statvfs(p).f_flag & os.ST_RDONLY for p in ("/app", "/snapshot")),
        scratch,
    )
    passed = True
    for name, check in zip(CHECKS, checks, strict=True):
        try:
            ok = bool(check())
        except Exception:
            ok = False
        report(name + (" pass" if ok else " fail"))
        passed &= ok
    if not passed:
        raise ValueError("fixture isolation failed")


def reason(error, launching):
    if isinstance(error, RuntimeError) and error.__cause__ is not None:
        error = error.__cause__
    if isinstance(error, subprocess.TimeoutExpired):
        return "timeout"
    if isinstance(error, subprocess.CalledProcessError):
        return SIGNALS.get(-error.returncode, "signal-other") if error.returncode < 0 else "exit"
    if isinstance(error, OSError):
        return "launch" if launching else "io"
    if isinstance(error, (json.JSONDecodeError, UnicodeError, IndexError, TypeError, KeyError)):
        return "malformed"
    return "comparison" if isinstance(error, ValueError) else "unexpected"


def signal_context(output, root):
    # Post-exit observations only. Linux reports the largest reaped child RSS
    # in KiB, not virtual address consumption or the cause of termination.
    try:
        size = os.fstat(output.fileno()).st_size
        state = "limit" if size >= 256 * 1024**2 else ("partial" if size else "empty")
    except Exception:
        state = "unknown"
    report("output " + state)
    try:
        fs = os.statvfs(root)
        state = "available" if fs.f_bavail and fs.f_favail else "exhausted"
    except Exception:
        state = "unknown"
    report("scratch-space " + state)
    try:
        rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        state = "unknown"
        if sys.platform == "linux" and rss > 0:
            state = "below-2g" if rss < 2 * 1024**2 else "at-least-2g"
    except Exception:
        state = "unknown"
    report("children-rss " + state)


def verify(binary, root, index, row):
    run = source._run_extractor
    stage, launching, failure = "preflight", False, None

    def observe(args, **kwargs):
        nonlocal stage, launching, failure
        stage = "traversal" if len(args) == 3 else ("pq" if index == "scoreboard" else "scopes")
        launching = True
        with diagnostic_pipe(index == "scoreboard" and stage == "traversal") as (reader, writer):
            try:
                run(args, stderr=writer, **kwargs)
            except Exception as error:
                category = reason(error, launching)
                if category.startswith("signal-"):
                    signal_context(kwargs["stdout"], root)
                if reader is not None and category == "signal-abrt":
                    writer.close()
                    failure = category + "-" + abort_clue(reader)
                raise
        launching = False
        if not os.fstat(kwargs["stdout"].fileno()).st_size:
            failure = "empty"
            raise ValueError("empty fixture output")

    try:
        # Keep the missing-binary control on the original verifier's launch path.
        missing = not Path(binary).exists()
        if not missing and (not Path(binary).is_file() or not os.access(binary, os.X_OK)):
            failure = "access"
            raise ValueError("inaccessible fixture binary")
        source._run_extractor = observe
        result = source.verify_sources(binary, root, index, row)
    except Exception as error:
        if launching and missing and isinstance(error, FileNotFoundError):
            failure = "missing"
        report(f"{index} {stage} {failure or reason(error, launching)}")
        raise
    finally:
        source._run_extractor = run
    report(f"{index} pass")
    return result


def runner_verified():
    # The runner can see the lock owner's PID in its own namespace. Keep
    # the private output locked until it has checked both maps and replied.
    fd = sys.stdout.fileno()
    fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        os.write(2, b"READY\n")
        return bool(select.select([0], [], [], 15)[0]) and os.read(0, 2) == b"Y"
    finally:
        fcntl.lockf(fd, fcntl.LOCK_UN)


def start(uid, gid, net):
    from scripts import paired_scan
    select = paired_scan.select

    def checked(archive, root, name, pin):
        verified = runner_verified()
        isolation(root, uid, gid, net)
        if not verified:
            raise ValueError("runner mapping unverified")
        select(archive, root, name, pin)

    paired_scan.select = checked
    paired_scan.verify_sources = verify
    paired_scan.parse()
