"""Offline integration for the disposable Ubuntu verify job. Never fetch a repository."""
import contextlib
import hashlib
import io
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile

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


def exercise(root, trusted):
    snapshot = root / "source.gz"

    def scan(name, pin):
        return paired_scan.isolated(name, pin, snapshot, trusted, startup_diagnostic=startup_diagnostic)

    fixture(snapshot, PIN)
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        paired_scan.emit(REQUEST, scan)
    row, = paired_control.recover(REQUEST, output.getvalue().splitlines())
    digest = paired_scan.digest({"src/lib.rs": hashlib.sha256(SOURCE).hexdigest()})
    for (check, _, points), expected in zip(row["source"], ([20, 20, 10, 20, 20], [0] * 5), strict=True):
        paired_scan.require(check == dict(files=1, manifests=0, sha256=digest))
        paired_scan.require(points == expected)

    # Exercise failures on both sides of archive selection in the disposable bundle.
    for comment, label in (("c" * 40, "archive"), (PIN, "pq-extraction")):
        if label == "pq-extraction":
            (trusted / "extract").unlink()
        fixture(snapshot, comment)
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                paired_scan.emit(REQUEST, scan)
        except paired_scan.StageError as error:
            paired_scan.require(error.args == (label,) and not output.getvalue())
        else:
            raise AssertionError("sandbox accepted an invalid fixture")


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
