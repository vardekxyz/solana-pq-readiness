"""Offline integration for the disposable Ubuntu verify job. Never fetch a repository."""
import contextlib
import fcntl
import hashlib
import io
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from tests import paired_probe

from scripts import paired_control, paired_scan

PIN = "a" * 40
NAME = "0dotxyz/marginfi-v2"
SOURCE = b"pub fn example() {}\n"
REQUEST = dict(main="b" * 40, day="2027-01-01", sequence=0, pins=[[NAME, PIN]])


# Only generated fixtures reach this classifier. Match independent clues so a
# generic first line cannot hide a more specific follow-up from Bubblewrap.
def bubblewrap_detail(prefix):
    messages = b" ".join(line.lower() for line in prefix[:4096].splitlines()[:4]
                         if line.startswith(b"bwrap:"))

    def match(groups):
        return next((label for label, tokens in groups if any(t in messages for t in tokens)), "unknown")

    stage = match((
        ("arguments", (b"together", b"conflict", b"mutually exclusive", b"cannot combine",
                       b"may not be used", b"multiple times", b"incompatible", b"requires --")),
        ("user-map", (b"uid_map", b"gid_map", b"setgroups", b"setuid", b"setgid", b"user id", b"group id")),
        ("user-namespace", (b"userns", b"user namespace", b"--unshare-user")),
        ("namespace", (b"unshare", b"clone", b"setns", b"cgroup", b"namespace")),
        ("network", (b"loopback", b"netlink", b"rtm_", b"network interface")),
        ("capabilities", (b"capability", b"capabilities", b"capset", b"capget", b"cap-", b"prctl")),
        ("session", (b"setsid", b"session", b"process group")),
        ("root", (b"pivot_root", b"pivot root", b"chroot", b"new root", b"make / slave", b"newroot")),
        ("working-dir", (b"chdir", b"working directory")),
        ("links", (b"symlink", b"symbolic link", b"readlink")),
        ("scratch", (b"tmpfs", b"--size", b"/tmpfs", b"temporary directory")),
        ("filesystem", (b"mkdir", b"creating dir", b"stat ", b"open ", b"resolve", b"realpath", b"filesystem", b"type of source", b"create dir")),
        ("launch", (b"exec", b"fork", b"spawn")),
    ))
    reason = match((
        ("policy", (b"apparmor", b"not permitted", b"disabled", b"prohibited")),
        ("unsupported", (b"not supported", b"unsupported", b"not implemented")),
        ("missing", (b"no such file", b"not found", b"does not exist")),
        ("invalid", (b"invalid argument", b"invalid value", b"unknown argument")),
        ("read-only", (b"read-only",)),
        ("exists", (b"file exists", b"already exists")),
        ("capacity", (b"no space", b"out of memory", b"cannot allocate", b"resource temporarily unavailable")),
    ))
    operand = match((
        ("user-try", (b"--unshare-user-try",)),
        ("user", (b"--unshare-user",)),
        ("all", (b"--unshare-all",)),
        ("archive", (b"/source.gz", b"/snapshot")),
        ("bundle", (b"/trusted", b"/app/", b"/app:")),
        ("proc", (b"/proc/",)),
        ("dev", (b"/dev/",)),
        ("system", (b"/usr/", b"/lib64", b"/bin/")),
    ))
    return f"bubblewrap/{stage}/{reason}/{operand}"


def startup_diagnostic(code, prefix):
    """Report only fixed labels, never tool messages, paths or arbitrary exit data."""
    exit_kind = {1: "one", 124: "timeout", 125: "wrapper", 126: "not-executable",
                 127: "not-found", 137: "killed"}.get(code, "signal" if code < 0 else "other")
    label = "no-output" if not prefix else "unknown"
    if prefix.startswith(b"bwrap:"):
        label = "bubblewrap"
        for token, category in ((b"option", "option"), (b"namespace", "namespace"),
                                (b"uid", "uid-map"), (b"gid", "gid-map"),
                                (b"mount", "mount"), (b"bind", "bind"),
                                (b"execvp", "exec"), (b"permission denied", "access")):
            if token in prefix.split(b"\n", 1)[0].lower():
                label = category
                break
        if label == "bubblewrap":
            label = bubblewrap_detail(prefix)
        if label == "access":
            first = prefix.split(b"\n", 1)[0]
            for token, category in ((b"/source.gz", "archive-access"), (b"/trusted", "bundle-access"),
                                    (b"/proc/", "proc-access"), (b"/usr/", "system-access")):
                if token in first:
                    label = category
                    break
    elif prefix.startswith(b"Traceback (most recent call last):"):
        label = "python-startup"
    elif prefix.startswith(b"sudo:"):
        label = "sudo"
    elif prefix.startswith((b"prlimit:", b"timeout:")):
        label = "wrapper"
    elif prefix.startswith((b"/usr/bin/python3:", b"Fatal Python error:")):
        label = "python-runtime"
    print(f"Sandbox startup diagnostic ({label}, {exit_kind})", file=sys.stderr)


def fixture(path, comment):
    with tarfile.open(path, "w:gz", pax_headers={"comment": comment}) as archive:
        source = tarfile.TarInfo(f"fixture-{PIN}/src/lib.rs")
        source.size = len(SOURCE)
        archive.addfile(source, io.BytesIO(SOURCE))


def labels(raw):
    allowed = {b"INERT " + item.encode(): item for item in paired_probe.LABELS}
    return tuple(allowed[line] for line in raw[:4096].splitlines()[:12] if line in allowed)


def host_identity():
    return os.getuid(), os.getgid(), os.stat("/proc/self/ns/net").st_ino


def lock_owner(fd):
    # Linux x86-64 struct flock. Only this fixture inherits the fresh,
    # anonymous stdout file. POSIX process locks do not transfer on fork.
    if sys.platform != "linux" or os.uname().machine != "x86_64":
        raise ValueError("unsupported observer")
    layout = struct.Struct("@hhqqi4x")
    query = layout.pack(fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0)
    kind, origin, start, length, pid = layout.unpack(fcntl.fcntl(fd, fcntl.F_GETLK, query))
    if (kind, origin, start, length) != (fcntl.F_WRLCK, os.SEEK_SET, 0, 0) or pid <= 1:
        raise ValueError("missing fixture lock")
    return pid


def runner_mapping(fd):
    try:
        uid, gid = os.getuid(), os.getgid()
        if not (uid == os.geteuid() > 0 and gid == os.getegid() > 0):
            return False
        pid = lock_owner(fd)
        handle = os.pidfd_open(pid)
        try:
            proc = Path("/proc") / str(pid)
            # Unlike the child's self maps, these are runner-relative.
            return (lock_owner(fd) == pid
                    and (proc / "uid_map").read_text().split() == ["65534", str(uid), "1"]
                    and (proc / "gid_map").read_text().split() == ["65534", str(gid), "1"]
                    and lock_owner(fd) == pid and not select.select([handle], [], [], 0)[0])
        finally:
            os.close(handle)
    except (OSError, ValueError, AttributeError, struct.error):
        return False


def synchronized_run(args, *, stdout, stderr, check):
    paired_scan.require(not check)
    # Retain timeout/prlimit, stdout file limits and the original sandbox.
    # Only the trusted fixture speaks this one-shot protocol before selection.
    # Popen.__exit__ would wait indefinitely if the bounded cleanup timed out.
    child = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.PIPE,
                             bufsize=0, start_new_session=True)
    with contextlib.closing(child.stdin), contextlib.closing(child.stderr):
        reaped = False
        try:
            if not select.select([child.stderr], [], [], 15)[0]:
                raise ValueError("fixture handshake timeout")
            prefix = child.stderr.read(4097)
            verified = prefix == b"READY\n" and runner_mapping(stdout.fileno())
            print("Inert runner-mapping", "pass" if verified else "fail", flush=True, file=sys.stderr)
            if prefix == b"READY\n":
                child.stdin.write(b"Y" if verified else b"N")
                prefix = b""
            child.stdin.close()
            # At most the fixed diagnostic prefix. Fail closed on excess.
            deadline = time.monotonic() + 375
            raw = prefix
            while len(raw) <= 4096:
                if not select.select([child.stderr], [], [], max(0, deadline - time.monotonic()))[0]:
                    raise ValueError("fixture diagnostic timeout")
                block = child.stderr.read(4097 - len(raw))
                if not block:
                    break
                raw += block
            stderr.write(raw[:4096])
            paired_scan.require(len(raw) <= 4096 and b"READY\n" not in raw)
            code = child.wait(timeout=max(0, deadline - time.monotonic()))
            reaped = True
            if prefix and code:
                startup_diagnostic(code, raw)
            paired_scan.require(verified)
            return subprocess.CompletedProcess(args, code)
        finally:
            if not reaped:
                # Do not poll/reap an exited leader before cleanup. A descendant
                # may still hold the pipe and the unreaped PID pins the group ID.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=10)


def exercise(root, trusted):
    snapshot = root / "source.gz"
    shutil.copyfile(Path(paired_probe.__file__), trusted / "paired_probe.py")
    identity = host_identity()
    observed = []

    def launch(args, **kwargs):
        # Replace only the Python entry point inside the actual production sandbox.
        args = list(args)
        i = args.index("-c") + 1
        paired_scan.require(args[i].endswith("from scripts.paired_scan import parse; parse()"))
        args[i] = f"import sys; sys.path.insert(0,'/app'); import paired_probe; paired_probe.start{identity}"
        try:
            return synchronized_run(args, **kwargs)
        finally:
            stream = kwargs["stderr"]
            stream.seek(0)
            observed.extend(labels(stream.read(4096)))

    def scan(name, pin):
        with patch.object(paired_scan, "subprocess", SimpleNamespace(run=launch)):
            return paired_scan.isolated(name, pin, snapshot, trusted, startup_diagnostic=startup_diagnostic)

    failed = False
    for case, expected, suffix in (
            ("valid", None, paired_probe.SUCCESS),
            ("wrong-pin", "archive", ()),
            ("missing-binary", "pq-extraction", ("scoreboard traversal missing",))):
        observed.clear()
        output = io.StringIO()
        ok = False
        try:
            if case == "missing-binary":
                (trusted / "extract").unlink()
            fixture(snapshot, "c" * 40 if case == "wrong-pin" else PIN)
            with contextlib.redirect_stdout(output):
                paired_scan.emit(REQUEST, scan)
            paired_scan.require(expected is None)
            row, = paired_control.recover(REQUEST, output.getvalue().splitlines())
            digest = paired_scan.digest({"src/lib.rs": hashlib.sha256(SOURCE).hexdigest()})
            for (check, _, points), scores in zip(row["source"], ([20, 20, 10, 20, 20], [0] * 5), strict=True):
                paired_scan.require(check == dict(files=1, manifests=0, sha256=digest))
                paired_scan.require(points == scores)
            ok = True
        except paired_scan.StageError as error:
            ok = expected is not None and error.args == (expected,) and not output.getvalue()
        except Exception:
            ok = False
        ok = ok and tuple(observed) == paired_probe.PASSED + suffix
        print("Inert", case, "pass" if ok else "fail", *observed, flush=True)
        failed |= not ok
    if failed:
        raise AssertionError("offline sandbox verification failed")


def check(binary):
    # The runner has a non-loopback interface. The child permits only loopback.
    paired_scan.require(any(name != "lo" for _, name in socket.if_nameindex()))
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        paired_scan.require(root.stat().st_mode & 0o777 == 0o700)
        trusted = root / "trusted"
        trusted.mkdir()
        # Match the production bundle, reusing the suite's already built Lean extractor.
        with tempfile.TemporaryFile() as bundle:
            subprocess.run(["git", "archive", "HEAD", "audit.py", "constellation.py",
                            "scripts", "verification", "compat", "data"], stdout=bundle,
                           check=True, timeout=30)
            bundle.seek(0)
            subprocess.run(["tar", "-x", "-C", trusted], stdin=bundle, check=True, timeout=30)
        shutil.copy2(binary, trusted / "extract")
        exercise(root, trusted)
