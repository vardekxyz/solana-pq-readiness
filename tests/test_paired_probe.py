"""Offline regression checks without launching sandbox processes."""
import contextlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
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
                        (subprocess.CalledProcessError(-9, "private"), "signal"),
                        (subprocess.TimeoutExpired("private", 1), "timeout"),
                        (b"", "empty"), (b"private", "malformed"), (b"[]", "comparison")):
                    def invoke(args, **kwargs):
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
                    self.assertEqual(err.getvalue(), f"INERT {index} {phase} {expected}\n")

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
            with tempfile.TemporaryDirectory() as folder, patch.object(fixture.subprocess, "run", run), \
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
        from types import SimpleNamespace
        from unittest.mock import patch
        caps = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
        for bad in (None, *probe.CHECKS):
            def proc_text(path):
                if path.name == "status":
                    return "\n".join(f"{key}: {int(bad == 'capabilities')}" for key in caps)
                return "65534 1001 1" if bad != "mapping" else "0 0 65536"

            def limits(kind):
                return ((3 * 1024**3 if kind == probe.resource.RLIMIT_AS else 256 * 1024**2),) * 2

            env = {"HOME": "/tmp", "PATH": "/usr/bin:/bin"}
            if bad == "environment":
                env["UNEXPECTED"] = "private"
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
                with contextlib.redirect_stderr(err), self.assertRaises(ValueError) if bad else contextlib.nullcontext():
                    probe.isolation(Path("/tmp/fixture"), 1001, 1001, 2 if bad == "network" else 1)
            self.assertEqual(err.getvalue(), "".join(
                f"INERT {key} {'fail' if key == bad else 'pass'}\n" for key in probe.CHECKS))
