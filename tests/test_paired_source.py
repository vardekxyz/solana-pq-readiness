import contextlib
import hashlib
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from scripts import paired_control as control, paired_scan as scan
from verification.check import FLAGS, COUNTS
from tests.test_workflows import load_yaml

SHA = "a" * 40
NAMES = list(scan.ITEMS)[:2]
REQUEST = dict(main=SHA, sequence=0, day="2027-01-01", pins=[[n, SHA] for n in NAMES])
ACTOR = {"id": 93952610, "login": "0xNyk"}
REPO = dict(full_name=scan.REPO, id=1520028565, private=False, visibility="public",
            default_branch="main", archived=False)
COMMIT = dict(sha=SHA, commit=dict(verification=dict(verified=True, reason="valid")))
CHECK = dict(files=1, manifests=0, sha256="0" * 64)
FACTS = dict.fromkeys(FLAGS, False) | dict.fromkeys(COUNTS, 0)
DATA = [[CHECK, FACTS, [0] * 5], [CHECK, [], [0] * 5]]


class Paired(unittest.TestCase):
    def test_identity(self):
        scan.trusted(REPO, COMMIT, [ACTOR, ACTOR], SHA)
        for override in (dict(private=True), dict(visibility="internal"), dict(id=1503729877),
                         dict(archived=True), dict(default_branch="other")):
            with self.assertRaises(ValueError):
                scan.trusted(REPO | override, COMMIT, [ACTOR, ACTOR], SHA)
        for position in range(2):
            for change in (dict(login="other"), dict(id=1)):
                actors = [ACTOR, ACTOR]
                actors[position] = ACTOR | change
                with self.assertRaises(ValueError):
                    scan.trusted(REPO, COMMIT, actors, SHA)
        with self.assertRaises(ValueError):
            scan.trusted(REPO, COMMIT, [ACTOR, ACTOR], "b" * 40)
        with self.assertRaises(ValueError):
            scan.trusted(REPO, dict(sha=SHA, commit=dict(verification=dict(verified=False))),
                         [ACTOR, ACTOR], SHA)

    def test_cost(self):
        path = Path(scan.WORKFLOW)
        workflow = path.read_text()
        control.verify_cost(workflow)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), control.WORKFLOW_SHA256)
        doc = load_yaml(path)
        self.assertEqual(set(doc.get("on") or doc.get(True) or doc["true"]), {"workflow_dispatch"})
        self.assertEqual(doc["permissions"], {"contents": "read"})
        self.assertEqual(list(doc["jobs"]), ["source"])
        for guard in ("github.triggering_actor", "github.actor_id", "github.repository_id",
                      "github.ref_protected", "github.run_attempt", "github.event.repository.visibility"):
            self.assertIn(guard, doc["jobs"]["source"]["if"])
        for change in ("ubuntu-24.04", "ubuntu-latest", "blacksmith-4vcpu", "self-hosted",
                       "ubuntu-26.04-large", "ubuntu-26.04-arm", "ubuntu-26.04\n    runs-on: paid"):
            with self.assertRaises(ValueError):
                control.verify_cost(workflow.replace("ubuntu-26.04", change))
        for extra in ("actions/cache", "actions/upload-artifact", "packages: write", "schedule:"):
            with self.assertRaises(ValueError):
                control.verify_cost(workflow + extra)

    def test_admission_requires_both_workflow_pins_before_network(self):
        day = control.dt.datetime.now(control.ZoneInfo("Europe/Berlin")).date().isoformat()
        source = Path(scan.WORKFLOW).read_bytes()
        drift = source + b"# unreviewed\n"
        with patch.object(control.subprocess, "check_output", side_effect=[SHA, b""] * 3), \
                patch.object(control, "api") as api:
            for blob, supplied in ((source, "0"*64), (drift, control.WORKFLOW_SHA256),
                                   (drift, hashlib.sha256(drift).hexdigest())):
                with patch.object(Path, "read_bytes", return_value=blob), self.assertRaises(ValueError):
                    control.preflight(SHA, supplied, day)
            api.assert_not_called()

    def test_receipts(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scan.emit(REQUEST, lambda *_: DATA)
        lines = buf.getvalue().splitlines()
        self.assertEqual([x["repo"] for x in control.recover(REQUEST, lines)], NAMES)
        self.assertEqual(len(control.recover(REQUEST, lines[:1], partial=True)), 1)
        for bad in ([], lines[:-1], lines[1:], lines[::-1], lines + lines,
                    [lines[0].replace("00000000", "11111111"), *lines[1:]]):
            with self.assertRaises(ValueError):
                control.recover(REQUEST, bad)
        with self.assertRaises(ValueError):
            control.recover(REQUEST | {"day": "2027-01-02"}, lines)
        with self.assertRaises(ValueError):
            scan.validate([DATA[0], [CHECK, [["foreign"]], [0]*5]])
        with self.assertRaises(ValueError):
            scan.batch(REQUEST | {"pins": REQUEST["pins"] * 2})

    def test_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("../escape.rs", "lib.rs"):
                with tarfile.open(root/"a.gz", "w:gz", pax_headers={"comment": SHA}) as t:
                    for rel in (name, "README.md", "Cargo.toml"):
                        item = tarfile.TarInfo("test-" + SHA + "/" + rel)
                        item.size = 1
                        t.addfile(item, io.BytesIO(b"x"))
                    link = tarfile.TarInfo("test-" + SHA + "/link.rs")
                    link.type = tarfile.SYMTYPE
                    link.linkname = "/etc/passwd"
                    t.addfile(link)
                if name.startswith("."):
                    with self.assertRaises(ValueError):
                        scan.select(root/"a.gz", root, "test", SHA)
                else:
                    scan.select(root/"a.gz", root, "test", SHA)
                    self.assertEqual(sorted(p.name for p in root.iterdir()), ["Cargo.toml", "a.gz", "lib.rs"])

    def test_dispatch_stops_before_post(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(control, "remaining", return_value=REQUEST["pins"]), \
                patch.object(control, "preflight", side_effect=ValueError), patch.object(control, "api") as api:
            with self.assertRaises(ValueError):
                control.dispatch(Path(tmp), REQUEST["day"], SHA, "", "", "", 1)
            api.assert_not_called()
            self.assertFalse(list(Path(tmp).glob("*.request")))

    def test_resume_and_failed_prefix(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(control, "pending", return_value=[]) as pending:
            directory = Path(tmp)
            pending.side_effect = lambda *_: [p[:] for p in REQUEST["pins"]]
            path = directory / f"paired-{REQUEST['day']}-{scan.digest(REQUEST)}.request"
            path.write_text(scan.encode(REQUEST))
            args = (directory, REQUEST["day"], SHA, "")
            with self.assertRaises(FileNotFoundError):
                control.remaining(*args)
            checkpoint = path.with_suffix(".checkpoint")
            checkpoint.write_text(scan.encode(dict(lines=[], partial=True)))
            self.assertEqual(control.remaining(*args), REQUEST["pins"])
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                scan.emit(REQUEST, lambda *_: DATA)
            checkpoint.write_text(scan.encode(dict(lines=log.getvalue().splitlines()[:1], partial=True)))
            self.assertEqual(control.remaining(*args), REQUEST["pins"][1:])
            checkpoint.write_text(scan.encode(dict(lines=log.getvalue().splitlines(), partial=False)))
            self.assertEqual(control.remaining(*args), [])
            self.assertEqual(control.remaining(*args), [])

    def test_only_reconciled_empty_run_crosses_main(self):
        old = dict(day="2027-01-01", main="e8ff38ea0cd46bc7bb03a8697199179959c28e6b", sequence=0,
                   pins=[["0dotxyz/marginfi-v2", "a0b0805315605651c8480d43442f68a1e56f20dd"]])
        self.assertEqual(scan.digest(old), control.EMPTY_REQUEST)
        checkpoint = dict(run=53116177400, lines=[], partial=True)
        self.assertEqual(scan.digest(checkpoint), "a3c38a8a97f1e083238e46703398a8e49d466b40098d3b683df8f71ce8ed6293")
        with tempfile.TemporaryDirectory() as tmp, patch.object(control, "pending", side_effect=lambda *_: old["pins"][:]), \
                patch.object(control.subprocess, "run") as ancestry:
            directory = Path(tmp)
            args = (directory, old["day"], SHA, control.JAN1_MANIFEST)

            def add(req, result):
                path = directory / f"paired-{old['day']}-{scan.digest(req)}.request"
                path.write_text(scan.encode(req))
                if result is not None:
                    path.with_suffix(".checkpoint").write_text(scan.encode(result))
                return path

            with self.assertRaises(ValueError):
                control.remaining(*args)
            path = add(old, None)
            with self.assertRaises(ValueError):
                control.remaining(*args)
            for change in (dict(partial=False), dict(run=1), dict(lines=["unknown"]),
                           dict(lines=["SOLPQ1 invalid"]), dict(partial=1), dict(status="pending")):
                add(old, checkpoint | change)
                with self.assertRaises(ValueError):
                    control.remaining(*args)
            add(old, checkpoint)
            self.assertEqual(control.remaining(*args), old["pins"])
            ancestry.assert_called_with(["git", "merge-base", "--is-ancestor", control.QUALIFIED_MAIN, SHA], check=True)
            ancestry.side_effect = control.subprocess.CalledProcessError(1, "git")
            with self.assertRaises(control.subprocess.CalledProcessError):
                control.remaining(*args)
            ancestry.side_effect = None
            path.write_text(scan.encode(old) + " ")
            with self.assertRaises(ValueError):
                control.remaining(*args)
            add(old, checkpoint)
            current = old | dict(main=SHA, sequence=1)
            for req, run in ((current, 53116177400), (old | dict(sequence=1), 2), (current | dict(sequence=0), 2)):
                other = add(req, checkpoint | dict(run=run))
                with self.assertRaises(ValueError):
                    control.remaining(*args)
                other.unlink()
                other.with_suffix(".checkpoint").unlink()
            log = io.StringIO()
            with contextlib.redirect_stdout(log):
                scan.emit(current, lambda *_: DATA)
            add(current, dict(run=2, partial=False, lines=log.getvalue().splitlines()))
            self.assertEqual(control.remaining(*args), [])

    def test_untrusted_manifest_and_expired_cost_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/"SHA256SUMS").write_text("different")
            with self.assertRaises(ValueError):
                control.pending(directory, REQUEST["day"], "0"*64)
            with self.assertRaises(ValueError):
                control.preflight(SHA, "", "2000-01-01")

    def test_sandbox_diagnostic_channel(self):
        for code, payload, expected in (
                (1, b"failed archive\n", "archive"),
                (1, b"failed archive\nprivate", "sandbox-process"),
                (124, b"failed archive\n", "sandbox-process"),
                (1, b"", "sandbox-process"),
                (1, b"failed SOLPQ1 private\n", "sandbox-process"),
                (0, b"failed archive\n", "sandbox-output"),
                (0, b"x" * 12002, "sandbox-output"),
                (1, scan.encode(DATA).encode(), "sandbox-process"),
                (0, scan.encode(DATA).encode(), None)):
            def child(args, *, stdout, stderr, check):
                self.assertNotIn("sudo", args)
                self.assertEqual(args[args.index("--fsize=268435456") + 1], "/usr/bin/bwrap")
                self.assertIn("--unshare-all", args)
                self.assertIn("--unshare-user", args)
                for flag in ("--uid", "--gid"):
                    self.assertEqual(args[args.index(flag) + 1], "65534")
                self.assertEqual(args[args.index("--cap-drop") + 1], "ALL")
                self.assertEqual([args[i+2] for i, opt in enumerate(args) if opt == "--ro-bind"],
                                 ["/usr", "/app", "/snapshot"])
                self.assertIn("--clearenv", args)
                self.assertEqual([args[i+1:i+3] for i, opt in enumerate(args) if opt == "--setenv"],
                                 [["PATH", "/usr/bin:/bin"], ["HOME", "/tmp"],
                                  ["LEAN_NUM_THREADS", "1"], ["LEAN_STACK_SIZE_KB", "262144"]])
                self.assertEqual(stderr, scan.subprocess.DEVNULL)
                stdout.write(payload)
                return scan.subprocess.CompletedProcess(args, code)

            with self.subTest(code=code, expected=expected), patch.object(scan.subprocess, "run", child):
                if expected:
                    with self.assertRaises(scan.StageError) as caught:
                        scan.isolated(NAMES[0], SHA, "archive", "trusted")
                    self.assertEqual(caught.exception.args, (expected,))
                else:
                    self.assertEqual(scan.isolated(NAMES[0], SHA, "archive", "trusted"), DATA)

    def test_failure_logs_are_fixed_and_no_receipt(self):
        for error, label in ((RuntimeError("private"), "unknown"),
                             (scan.StageError("private"), "unknown"),
                             (scan.StageError("pq-extraction"), "pq-extraction")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), patch.object(scan, "run", side_effect=error), \
                    self.assertRaises(SystemExit) as caught:
                scan.main()
            self.assertEqual(buf.getvalue(), "")
            self.assertEqual(caught.exception.code,
                             f"Source batch incomplete ({label}). Preserve verified checkpoints only.")

    def test_parser_refuses_wrong_identity_or_network(self):
        for uid, euid, devices in ((0, 65534, [(1, "lo")]), (65534, 0, [(1, "lo")]),
                                   (65534, 65534, [(1, "lo"), (2, "eth0")])):
            buf = io.StringIO()
            with patch("resource.setrlimit"), patch("os.getuid", return_value=uid), \
                    patch("os.getgid", return_value=65534), patch("os.geteuid", return_value=euid), \
                    patch("os.getegid", return_value=65534), patch("socket.if_nameindex", return_value=devices), \
                    patch.object(scan, "select") as select, contextlib.redirect_stdout(buf), \
                    self.assertRaises(SystemExit) as caught:
                scan.parse()
            self.assertEqual(caught.exception.code, 1)
            select.assert_not_called()
            self.assertEqual(buf.getvalue(), "failed sandbox-check\n")

    def test_inner_failure_survives_outer_stage(self):
        with self.assertRaises(scan.StageError) as caught:
            with scan.stage("receipt"), scan.stage("workspace"), scan.stage("fetch"):
                raise ValueError("private")
        self.assertEqual(caught.exception.args, ("fetch",))

    def test_synthetic_startup_diagnostics_are_bounded_and_fail_closed(self):
        from tests.paired_sandbox import startup_diagnostic

        for code, prefix, expected in (
                (1, b"bwrap: Creating new namespace failed", "namespace, one"),
                (1, b"bwrap: Invalid option", "option, one"),
                (1, b"bwrap: /tmp/private/trusted: Permission denied", "bundle-access, one"),
                (1, b"bwrap: /tmp/private/source.gz: Permission denied", "archive-access, one"),
                (1, b"bwrap: /unknown: Permission denied", "access, one"),
                (1, b"Traceback (most recent call last):", "python-startup, one"),
                (127, b"sudo: ", "sudo, not-found"),
                (124, b"unclassified", "unknown, timeout"),
                (-9, b"unclassified", "unknown, signal")):
            def child(args, *, stdout, stderr, check):
                stderr.write(prefix + b"\nprivate SOLPQ1 " + b"x" * 8192)
                return scan.subprocess.CompletedProcess(args, code)

            def classify(status, data):
                self.assertEqual(len(data), 4096)
                startup_diagnostic(status, data)

            out, err = io.StringIO(), io.StringIO()
            with patch.object(scan.subprocess, "run", child), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err), self.assertRaises(scan.StageError) as caught:
                scan.isolated(NAMES[0], SHA, "archive", "trusted", startup_diagnostic=classify)
            self.assertEqual(caught.exception.args, ("sandbox-process",))
            self.assertEqual(out.getvalue(), "")
            self.assertEqual(err.getvalue(), f"Sandbox startup diagnostic ({expected})\n")

    def test_sandbox_rejects_root_and_changed_identity_before_launch(self):
        for uid, effective in ((0, 0), (1001, 0), (1001, 1002)):
            with patch("os.getuid", return_value=uid), patch("os.geteuid", return_value=effective), \
                    patch.object(scan.subprocess, "run") as launch, self.assertRaises(ValueError):
                scan.isolated(NAMES[0], SHA, "archive", "trusted")
            launch.assert_not_called()

    def test_synthetic_bubblewrap_detail_has_only_fixed_labels(self):
        from tests.paired_sandbox import startup_diagnostic

        for message, detail in (
                (b"--unshare-user and --unshare-user-try cannot be used together",
                 "arguments/unknown/user-try"),
                (b"setup failed\nbwrap: Creating user namespace: Operation not permitted",
                 "user-namespace/policy/unknown"),
                (b"setgroups: Operation not permitted", "user-map/policy/unknown"),
                (b"loopback: RTM_NEWADDR: Operation not permitted", "network/policy/unknown"),
                (b"capset: Invalid argument", "capabilities/invalid/unknown"),
                (b"pivot_root: No such file", "root/missing/unknown"),
                (b"symlink /lib64: File exists", "links/exists/system"),
                (b"chdir /app/private: No such file", "working-dir/missing/bundle"),
                (b"mkdir /dev/private: Read-only file system", "filesystem/read-only/dev"),
                (b"tmpfs: No space left", "scratch/capacity/unknown"),
                (b"fork: Resource temporarily unavailable", "launch/capacity/unknown"),
                (b"private\n::warning::setgroups\nSOLPQ1 private", "unknown/unknown/unknown"),
                (b"x" * 4096 + b"\nbwrap: setgroups", "unknown/unknown/unknown")):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                startup_diagnostic(1, b"bwrap: " + message)
            self.assertEqual(err.getvalue(), f"Sandbox startup diagnostic (bubblewrap/{detail}, one)\n")
