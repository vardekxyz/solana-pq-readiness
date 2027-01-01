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
