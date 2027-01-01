"""Offline regression checks without launching sandbox processes."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import paired_probe as probe, paired_sandbox as fixture
from scripts import paired_scan as scan


class FixtureDiagnostics(unittest.TestCase):
    def test_extract_failures(self):
        for index, mode in (("scoreboard", "pq"), ("constellation", "scopes")):
            for phase in ("traversal", mode):
                for outcome, expected in (
                        (FileNotFoundError("private"), "launch"),
                        (subprocess.CalledProcessError(127, "private"), "exit"),
                        (subprocess.CalledProcessError(-9, "private"), "signal-kill"),
                        (subprocess.TimeoutExpired("private", 1), "timeout"),
                        (b"", "empty"), (b"private", "malformed"), (b"[]", "comparison")):
                    def invoke(args, **kwargs):
                        if index == "scoreboard" and len(args) == 3:
                            self.assertTrue(probe.os.get_blocking(kwargs["stderr"].fileno()))
                        else:
                            self.assertIs(kwargs["stderr"], subprocess.DEVNULL)
                        if (len(args) == 3) != (phase == "traversal"):
                            kwargs["stdout"].write(b"ok")
                        elif isinstance(outcome, bytes):
                            kwargs["stdout"].write(outcome)
                        else:
                            raise outcome
                        kwargs["stdout"].flush()

                    def verify(binary, root, key, row):
                        with tempfile.TemporaryFile() as output:
                            probe.source._run_extractor([binary, key, root], stdout=output)
                            if phase != "traversal":
                                output.seek(0)
                                output.truncate()
                                probe.source._run_extractor([binary, mode], stdout=output)
                            output.seek(0)
                            probe.json.loads(output.read())
                            raise ValueError("private")

                    err = io.StringIO()
                    with self.subTest(index=index, phase=phase, reason=expected), \
                            patch.object(probe.source, "_run_extractor", invoke), \
                            patch.object(probe.source, "verify_sources", verify), \
                            contextlib.redirect_stderr(err), self.assertRaises(Exception):
                        probe.verify(sys.executable, Path("."), index, {})
                    lines = err.getvalue().splitlines()
                    self.assertEqual(lines[-1], f"INERT {index} {phase} {expected}")
                    self.assertEqual(len(lines), 4 if expected == "signal-kill" else 1)
                    self.assertNotIn("private", err.getvalue())

    def test_wrapped_signal_context_and_receipt_rejection(self):
        for number, category in ((probe.signal.SIGABRT, "abrt"), (probe.signal.SIGXFSZ, "xfsz"),
                                 (probe.signal.SIGSEGV, "segv"), (999, "other")):
            def invoke(binary, root, index, row):
                with tempfile.TemporaryFile() as output:
                    probe.source._run_extractor([binary, index, root], stdout=output)

            def scan_one(*args):
                probe.verify(sys.executable, Path("."), "scoreboard", {})

            err, out = io.StringIO(), io.StringIO()
            failure = subprocess.CalledProcessError(-number, "private", stderr=b"private")
            with patch.object(probe.source, "verify_sources", invoke), \
                    patch.object(subprocess, "run", side_effect=failure) as run, \
                    patch.object(probe.os, "statvfs", side_effect=OSError("private")), \
                    patch.object(probe.resource, "getrusage", side_effect=OSError("private")), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
                scan.emit(fixture.REQUEST, scan_one)
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(run.call_count, 1)
            self.assertTrue(run.call_args.kwargs["stderr"].closed)
            if category == "abrt":
                category = "abrt-silent"
            expected = ("output empty", "scratch-space unknown", "children-rss unknown",
                        "scoreboard traversal signal-" + category)
            self.assertEqual(err.getvalue(), "".join("INERT " + item + "\n" for item in expected))
            prefix = "".join("INERT " + item + "\n" for item in probe.PASSED + ("scoreboard pass",))
            self.assertEqual(fixture.labels((prefix + err.getvalue()).encode())[-4:], expected)

    def test_inert_abort_clues_never_echo_stderr(self):
        for raw, expected in (
                (b"pthread_create: Cannot allocate memory", "thread-memory"),
                (b"pthread_create failed", "thread"), (b"mmap failed", "mapping"),
                (b"stack overflow", "stack"), (b"Assertion private failed", "assertion"),
                (b"double free", "allocator"), (b"std::bad_alloc", "allocation"),
                (b"std::system_error: Resource temporarily unavailable", "resource"),
                (b"std::runtime_error", "runtime"), (b"PANIC", "panic"),
                (b"x"*4096 + b"pthread_create", "inconclusive"), (b"\xff", "other")):
            def invoke(binary, root, index, row):
                with tempfile.TemporaryFile() as output:
                    probe.source._run_extractor([binary, index, root], stdout=output)

            def abort(*args, stderr, **kwargs):
                stderr.write(raw + b"\nINERT scoreboard pass\nSOLPQ1 private")
                raise subprocess.CalledProcessError(-probe.signal.SIGABRT, "private")

            err, out = io.StringIO(), io.StringIO()
            with patch.object(probe.source, "verify_sources", invoke), \
                    patch.object(subprocess, "run", side_effect=abort), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
                scan.emit(fixture.REQUEST, lambda *_: probe.verify(sys.executable, Path("."), "scoreboard", {}))
            self.assertEqual(out.getvalue(), "")
            labels = fixture.labels(err.getvalue().encode())
            self.assertEqual(len(labels), 4)
            self.assertEqual(labels[-1], "scoreboard traversal signal-abrt-" + expected)
            self.assertEqual(err.getvalue(), "".join("INERT " + item + "\n" for item in labels))

    def test_verbose_blocking_child_matches_discard(self):
        # Four MiB exceeds a normal runner pipe. No network or external inputs.
        code = """import os
assert os.get_blocking(2)
for _ in range(1024):
    assert os.write(2, b'x' * 4096) == 4096
raise SystemExit(17)
"""
        def run(stderr):
            return subprocess.run([sys.executable, "-I", "-B", "-S", "-c", code],
                                  stderr=stderr, timeout=10).returncode

        baseline = run(subprocess.DEVNULL)
        self.assertEqual(baseline, 17)
        with probe.diagnostic_pipe(True) as (result, writer):
            self.assertEqual(run(writer), baseline)
        self.assertEqual(result, ["inconclusive"])
        self.assertTrue(writer.closed)

    def test_incomplete_capture_blocks_even_if_extractor_returns(self):
        def invoke(binary, root, index, row):
            with tempfile.TemporaryFile() as output:
                probe.source._run_extractor([binary, index, root], stdout=output)

        for lingering in (True, False):
            def drain(reader, stop, result):
                if lingering:
                    result.append("silent")

            err, out = io.StringIO(), io.StringIO()
            with patch.object(probe.source, "verify_sources", invoke), \
                    patch.object(probe.source, "_run_extractor", return_value=None), \
                    patch.object(probe, "drain", side_effect=drain), \
                    patch.object(probe.threading.Thread, "is_alive", return_value=lingering), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), self.assertRaises(ValueError):
                scan.emit(fixture.REQUEST, lambda *_: probe.verify(sys.executable, Path("."), "scoreboard", {}))
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(err.getvalue(), "INERT scoreboard traversal capture-inconclusive\n")

    def test_signal_resource_buckets(self):
        for size, free, rss, expected in (
                (1, 1, 1, ("output partial", "scratch-space available", "children-rss below-2g")),
                (256*1024**2, 0, 2*1024**2, ("output limit", "scratch-space exhausted", "children-rss at-least-2g"))):
            err = io.StringIO()
            with patch.object(sys, "platform", "linux"), \
                    patch.object(probe.os, "fstat", return_value=SimpleNamespace(st_size=size)), \
                    patch.object(probe.os, "statvfs", return_value=SimpleNamespace(f_bavail=free, f_favail=1)), \
                    patch.object(probe.resource, "getrusage", return_value=SimpleNamespace(ru_maxrss=rss)), \
                    contextlib.redirect_stderr(err):
                probe.signal_context(SimpleNamespace(fileno=lambda: 1), Path("."))
            self.assertEqual(fixture.labels(err.getvalue().encode()), expected)

    def test_redaction_and_preflight(self):
        raw = b"private\nINERT identity pass\nINERT mapping pass private\nSOLPQ1 private\n"
        self.assertEqual(fixture.labels(raw + b"x"*4096 + b"\nINERT inputs pass"), ("identity pass",))
        err = io.StringIO()
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stderr(err), self.assertRaises(ValueError):
            probe.verify(Path(folder), Path(folder), "scoreboard", {})
        self.assertEqual(err.getvalue(), "INERT scoreboard preflight access\n")

    def test_independent_controls_and_no_output_on_failure(self):
        for broken in ("valid", "wrong-pin", "missing-binary", None):
            cases = []

            def run(args, *, stdout, stderr, check):
                case = ("valid", "wrong-pin", "missing-binary")[len(cases)]
                cases.append(case)
                self.assertIn("--unshare-all", args)
                self.assertIn("--unshare-user", args)
                self.assertIn("--cap-drop", args)
                self.assertIn("paired_probe.start", args[args.index("-c") + 1])
                for item in probe.PASSED:
                    stderr.write(f"INERT {item}\n".encode())
                if case == "valid" and broken != case:
                    for item in probe.SUCCESS:
                        stderr.write(f"INERT {item}\n".encode())
                    digest = scan.digest({"src/lib.rs": fixture.hashlib.sha256(fixture.SOURCE).hexdigest()})
                    check = dict(files=1, manifests=0, sha256=digest)
                    from tests.test_paired_source import FACTS
                    stdout.write(scan.encode([[check, FACTS, [20, 20, 10, 20, 20]], [check, [], [0]*5]]).encode())
                    return subprocess.CompletedProcess(args, 0)
                if case == "wrong-pin":
                    stdout.write(b"failed pq-extraction\n" if case == broken else b"failed archive\n")
                else:
                    status = "traversal exit" if broken == case else "traversal missing"
                    stderr.write(f"INERT scoreboard {status}\n".encode())
                    stdout.write(b"failed pq-extraction\n")
                return subprocess.CompletedProcess(args, 1)

            out = io.StringIO()
            with tempfile.TemporaryDirectory() as folder, patch.object(fixture, "synchronized_run", run), \
                    patch.object(fixture.os, "getuid", return_value=1001), \
                    patch.object(fixture.os, "geteuid", return_value=1001), \
                    patch.object(fixture, "host_identity", return_value=(1001, 1001, 100)), \
                    contextlib.redirect_stdout(out):
                root = Path(folder)
                (root/"extract").touch()
                with self.assertRaises(AssertionError) if broken else contextlib.nullcontext():
                    fixture.exercise(root, root)
            self.assertEqual(cases, ["valid", "wrong-pin", "missing-binary"])
            self.assertNotIn("SOLPQ1", out.getvalue())
            self.assertNotIn("private", out.getvalue())

    def test_isolation_reports_only_boolean_labels(self):
        from unittest.mock import patch
        caps = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
        direct = "65534 1001 1"
        nested = "     65534          0          1\n"
        cases = [(bad, direct, direct, True) for bad in (None, *probe.CHECKS) if bad != "mapping"]
        cases.extend([(None, nested, nested, True), (None, nested, nested, False),
                      (None, "65534 123 1", "65534 456 1", True)])
        for invalid in ("", "65534 0 2", "0 0 1", "65534 -1 1", "65534 4294967295 1",
                        "65534 4294967296 1", "65534 private 1", "65534 1\n1", nested + direct,
                        "65534 01 1", "65534 1 1 extra", PermissionError("private")):
            cases.extend([("mapping", invalid, nested, True), ("mapping", nested, invalid, True)])
        cases.extend((key, direct, direct, True) for key in ("missing-pool", "wrong-pool", "missing-stack", "wrong-stack"))
        for bad, user, group, verified in cases:
            def proc_text(path):
                if path.name == "status":
                    return "\n".join(f"{key}: {int(bad == 'capabilities')}" for key in caps)
                row = {"uid_map": user, "gid_map": group}[path.name]
                if isinstance(row, Exception):
                    raise row
                return row

            def limits(kind):
                return ((3 * 1024**3 if kind == probe.resource.RLIMIT_AS else 256 * 1024**2),) * 2

            env = {"HOME": "/tmp", "PATH": "/usr/bin:/bin", "LEAN_NUM_THREADS": "1",
                   "LEAN_STACK_SIZE_KB": "262144"}
            if bad == "environment":
                env["UNEXPECTED"] = "private"
            elif bad and "-" in bad:
                key = "LEAN_NUM_THREADS" if bad.endswith("pool") else "LEAN_STACK_SIZE_KB"
                if bad.startswith("missing"):
                    del env[key]
                else:
                    env[key] = "0"
                bad = "environment"
            fs = SimpleNamespace(f_flag=0 if bad == "inputs" else probe.os.ST_RDONLY,
                                 f_blocks=1025 if bad == "scratch" else 1024, f_frsize=1024**2)
            err = io.StringIO()
            with contextlib.ExitStack() as stack:
                for key in ("getuid", "geteuid", "getgid", "getegid"):
                    stack.enter_context(patch.object(probe.os, key, return_value=0 if bad == "identity" else 65534))
                stack.enter_context(patch.object(probe.os, "environ", env))
                stack.enter_context(patch.object(probe.os, "statvfs", return_value=fs))
                stack.enter_context(patch.object(probe.socket, "if_nameindex", return_value=[(1, "lo")]))
                stack.enter_context(patch.object(probe.resource, "getrlimit", limits))
                stack.enter_context(patch.object(Path, "read_text", proc_text))
                stack.enter_context(patch.object(Path, "stat", return_value=SimpleNamespace(st_ino=2)))
                selected = stack.enter_context(patch.object(scan, "select"))
                stack.enter_context(patch.object(scan, "verify_sources"))
                stack.enter_context(patch.object(probe, "runner_verified", return_value=verified))

                def parse():
                    scan.select(None, Path("/tmp/fixture"), None, None)

                stack.enter_context(patch.object(scan, "parse", parse))
                out = io.StringIO()
                with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                    if bad or not verified:
                        with self.assertRaises(ValueError):
                            scan.emit(fixture.REQUEST, lambda *_: probe.start(1001, 1001, 2 if bad == "network" else 1))
                        selected.assert_not_called()
                        self.assertEqual(out.getvalue(), "")
                    else:
                        probe.start(1001, 1001, 1)
                        selected.assert_called_once()
            self.assertEqual(err.getvalue(), "".join(
                f"INERT {key} {'fail' if key == bad else 'pass'}\n" for key in probe.CHECKS))

    def test_runner_view_requires_live_owner_and_exact_nonroot_maps(self):
        uid, gid = "65534 1001 1", "65534 1002 1"
        for name, user, group, locks, dead in (
                ("exact", uid, gid, [42]*3, False),
                ("intermediate", "65534 0 1", gid, [42]*3, False),
                ("wrong-group", uid, uid, [42]*3, False),
                ("wrong-inner", "65533 1001 1", gid, [42]*3, False),
                ("multiple", uid, gid + "\n1 1 1", [42]*3, False),
                ("wide", "65534 1001 2", gid, [42]*3, False),
                ("empty", "", gid, [42]*3, False),
                ("denied", uid, PermissionError("private"), [42]*3, False),
                ("stale", uid, gid, [42]*3, True),
                ("reused", uid, gid, [42, 43], False),
                ("released", uid, gid, [42, 42, ValueError("private")], False)):
            with self.subTest(case=name), contextlib.ExitStack() as stack:
                for key in ("getuid", "geteuid", "getgid", "getegid"):
                    stack.enter_context(patch.object(fixture.os, key, return_value=1001 if "uid" in key else 1002))
                stack.enter_context(patch.object(fixture, "lock_owner", side_effect=locks))
                stack.enter_context(patch.object(fixture.os, "pidfd_open", create=True, return_value=9))
                close = stack.enter_context(patch.object(fixture.os, "close"))
                stack.enter_context(patch.object(Path, "read_text", side_effect=[user, group]))
                stack.enter_context(patch.object(fixture.select, "select", return_value=([9] if dead else [], [], [])))
                self.assertEqual(fixture.runner_mapping(5), name == "exact")
                close.assert_called_once_with(9)

    def test_lock_must_be_exclusive_whole_file_and_process_owned(self):
        layout = fixture.struct.Struct("@hhqqi4x")
        exclusive = fixture.fcntl.F_WRLCK
        for kind, length, pid in ((exclusive, 0, 42), (exclusive, 1, 42),
                                  (fixture.fcntl.F_UNLCK, 0, 42), (exclusive, 0, -1)):
            with patch.object(fixture.sys, "platform", "linux"), \
                    patch.object(fixture.os, "uname", return_value=SimpleNamespace(machine="x86_64")), \
                    patch.object(fixture.fcntl, "fcntl", return_value=layout.pack(kind, 0, 0, length, pid)):
                if kind == exclusive and not length and pid == 42:
                    self.assertEqual(fixture.lock_owner(7), 42)
                else:
                    with self.assertRaises(ValueError):
                        fixture.lock_owner(7)

    def test_runner_gate_precedes_selection(self):
        def parse():
            scan.select(None, None, None, None)

        for reply in (b"Y", b"N", b"", b"YY", None):
            with contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(scan, "parse", parse))
                select_archive = stack.enter_context(patch.object(scan, "select"))
                stack.enter_context(patch.object(scan, "verify_sources"))
                stack.enter_context(patch.object(probe, "isolation"))
                lock = stack.enter_context(patch.object(probe.fcntl, "lockf"))
                stack.enter_context(patch.object(probe.sys, "stdout"))
                ready = stack.enter_context(patch.object(probe.os, "write"))
                stack.enter_context(patch.object(probe.select, "select", return_value=([0] if reply else [], [], [])))
                stack.enter_context(patch.object(probe.os, "read", return_value=reply))
                with contextlib.nullcontext() if reply == b"Y" else self.assertRaises(ValueError):
                    probe.start(1001, 1002, 1)
                self.assertEqual(select_archive.call_count, int(reply == b"Y"))
                ready.assert_called_once_with(2, b"READY\n")
                self.assertEqual(lock.call_args.args[1], probe.fcntl.LOCK_UN)

    def test_synchronized_run_is_bounded_and_redacted(self):
        from unittest.mock import MagicMock
        ready = b"READY\n"
        for prefix, proof, data, expected in (
                (ready, True, b"INERT identity pass\n", True),
                (ready, False, b"private", False),
                (ready, True, b"x"*4097, False),
                (ready*2, True, b"", False),
                (b"private", True, b"", False),
                (None, True, b"", False)):
            child = MagicMock()
            child.stderr.read.side_effect = [prefix, data, b""]
            child.wait.return_value = 0
            child.poll.return_value = 0  # Exited leader with a descendant holding stderr.
            log = io.StringIO()
            with patch.object(fixture.subprocess, "Popen") as popen, \
                    patch.object(fixture.os, "killpg") as kill, \
                    patch.object(fixture.select, "select", return_value=([1] if prefix else [], [], [])), \
                    patch.object(fixture, "runner_mapping", return_value=proof) as mapping, \
                    contextlib.redirect_stderr(log), tempfile.TemporaryFile() as output:
                popen.return_value = child
                error = ValueError
                if prefix is None:
                    child.wait.side_effect = subprocess.TimeoutExpired("private", 10)
                    error = subprocess.TimeoutExpired
                with contextlib.nullcontext() if expected else self.assertRaises(error):
                    fixture.synchronized_run(["fixture"], stdout=output, stderr=io.BytesIO(), check=False)
                self.assertEqual(mapping.call_count, int(prefix == ready))
                if prefix == ready:
                    child.stdin.write.assert_called_once_with(b"Y" if proof else b"N")
                else:
                    child.stdin.write.assert_not_called()
                child.poll.assert_not_called()
                child.__exit__.assert_not_called()
                child.stderr.close.assert_called_once()
                child.stdin.close.assert_called()
                self.assertEqual(kill.call_count, int(prefix is None or len(data) > 4096 or prefix == ready*2))
                if kill.called:
                    kill.assert_called_once_with(child.pid, fixture.signal.SIGKILL)
                    child.wait.assert_called_once_with(timeout=10)
                self.assertEqual(output.tell(), 0)
                self.assertNotIn("private", log.getvalue())
