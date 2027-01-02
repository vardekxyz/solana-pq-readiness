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

    def test_jan1_frozen_deferral(self):
        old = dict(day="2027-01-01", main="e8ff38ea0cd46bc7bb03a8697199179959c28e6b", sequence=0,
                   pins=[["0dotxyz/marginfi-v2", "a0b0805315605651c8480d43442f68a1e56f20dd"]])
        self.assertEqual(scan.digest(old), control.EMPTY_REQUEST)
        checkpoint = dict(run=53116177400, lines=[], partial=True)
        self.assertEqual(scan.digest(checkpoint), "a3c38a8a97f1e083238e46703398a8e49d466b40098d3b683df8f71ce8ed6293")
        pins = old["pins"] + [[n, SHA] for n in scan.ITEMS if n not in (old["pins"][0][0], control.PLUGIN[0])]
        pins = pins[:88] + [control.PLUGIN] + pins[88:196]
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            args = (directory, old["day"], SHA, control.JAN1_MANIFEST)
            history = []

            def add(req, result):
                path = directory / f"paired-{old['day']}-{scan.digest(req)}.request"
                path.write_text(scan.encode(req))
                path.with_suffix(".checkpoint").write_text(scan.encode(result))
                if req["sequence"] <= 12:
                    history.append((req["sequence"], scan.digest(req), scan.digest(result)))
                return path

            def success(req, run):
                log = io.StringIO()
                with contextlib.redirect_stdout(log):
                    scan.emit(req, lambda *_: DATA)
                return dict(run=run, partial=False, lines=log.getvalue().splitlines())

            first = add(old, checkpoint)
            for i in range(1, 13):
                start = 0 if i == 1 else 1 + (i - 2) * 8
                req = old | dict(main=control.JAN1_MAIN, sequence=i, pins=pins[start:1 if i == 1 else start+8])
                result = success(req, i)
                if i == 12:
                    result.update(run=53135179645, partial=True, lines=result["lines"][:7])
                last = add(req, result)

            # Substitute synthetic history hashes only. Exercise real chain recovery and selection.
            changes = "scripts/paired_control.py\ntests/test_paired_source.py\n"
            with contextlib.ExitStack() as stack:
                mock = stack.enter_context
                mock(patch.object(control, "pending", side_effect=lambda *_: pins[:]))
                mock(patch.object(control, "DEFER_MAIN", SHA))
                mock(patch.object(control, "JAN1_HISTORY", scan.digest(history)))
                mock(patch.object(control, "PLUGIN_REQUEST", scan.digest(req)))
                mock(patch.object(control, "PLUGIN_CHECKPOINT", scan.digest(result)))
                ancestry = mock(patch.object(control.subprocess, "run"))
                git = mock(patch.object(control.subprocess, "check_output"))
                git.side_effect = lambda cmd, **kw: control.JAN1_MAIN if cmd[1] == "rev-parse" else changes
                self.assertEqual(control.remaining(*args), pins[88:])
                ancestry.assert_called_with(["git", "merge-base", "--is-ancestor", control.QUALIFIED_MAIN, SHA], check=True)
                with self.assertRaises(ValueError):
                    control.remaining(directory, "2027-01-02", SHA, control.JAN1_MANIFEST)
                ancestry.side_effect = control.subprocess.CalledProcessError(1, "git")
                with self.assertRaises(control.subprocess.CalledProcessError):
                    control.remaining(*args)
                ancestry.side_effect = None
                # A canonical, otherwise valid older receipt must still match the sealed history.
                prior = directory / f"paired-{old['day']}-{history[1][1]}.checkpoint"
                raw = prior.read_bytes()
                prior.write_text(scan.encode(json.loads(raw) | dict(run=999)))
                with self.assertRaises(ValueError):
                    control.remaining(*args)
                prior.write_bytes(raw)
                for parent, files in ((SHA, changes), (control.JAN1_MAIN, changes + "audit.py\n")):
                    with patch.object(control.subprocess, "check_output", side_effect=[parent, files]), self.assertRaises(ValueError):
                        control.remaining(*args)
                for path in (first, last, first.with_suffix(".checkpoint"), last.with_suffix(".checkpoint")):
                    raw = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(ValueError):
                        control.remaining(*args)
                    path.write_bytes(raw + b" ")
                    with self.assertRaises(ValueError):
                        control.remaining(*args)
                    path.write_bytes(raw)
                for path in (first, last):
                    cp = path.with_suffix(".checkpoint")
                    raw = cp.read_bytes()
                    for change in (dict(partial=False), dict(run=1), dict(lines=["unknown"]),
                                   dict(lines=["SOLPQ1 invalid"]), dict(partial=1), dict(status="pending")):
                        cp.write_text(scan.encode(json.loads(raw) | change))
                        with self.assertRaises(ValueError):
                            control.remaining(*args)
                    cp.write_bytes(raw)

                next_req = old | dict(main=SHA, sequence=13, pins=pins[89:97])
                for change, run in ((dict(sequence=12), 13), (dict(sequence=14), 13), ({}, 1),
                                    (dict(main=control.JAN1_MAIN), 13), (dict(pins=pins[90:98]), 13),
                                    (dict(pins=pins[88:96]), 13), (dict(pins=pins[1:9]), 13)):
                    bad = next_req | change
                    other = add(bad, success(bad, run))
                    with self.assertRaises(ValueError):
                        control.remaining(*args)
                    other.unlink()
                    other.with_suffix(".checkpoint").unlink()

                preflight = mock(patch.object(control, "preflight"))
                api = mock(patch.object(control, "api", return_value={"workflow_runs": []}))
                mock(contextlib.redirect_stdout(io.StringIO()))
                for i, start in enumerate(range(89, 197, 8), 13):
                    control.dispatch(*args, control.WORKFLOW_SHA256, old["day"], 8)
                    sent = json.loads(api.call_args.args[1]["inputs"]["batch"])
                    self.assertEqual(sent, next_req | dict(sequence=i, pins=pins[start:start+8]))
                    path = directory / f"paired-{old['day']}-{scan.digest(sent)}.request"
                    self.assertEqual(json.loads(path.read_bytes()), sent)
                    with self.assertRaises(ValueError):
                        control.dispatch(*args, control.WORKFLOW_SHA256, old["day"], 8)
                    path.with_suffix(".checkpoint").write_text(scan.encode(success(sent, i)))
                self.assertEqual(control.remaining(*args), [control.PLUGIN])
                with self.assertRaises(ValueError):
                    control.reconcile(*args)
                with self.assertRaises(ValueError):
                    control.dispatch(*args, control.WORKFLOW_SHA256, old["day"], 8)
                with self.assertRaises(ValueError):
                    control.dispatch(*args, control.WORKFLOW_SHA256, old["day"], 1, retry_failed=True)
                self.assertEqual(preflight.call_count, 14)
                self.assertEqual(api.call_count, 42)

                # Only a controller-only successor can use the sealed, exhausted history.
                successor = "b" * 40
                claim = directory / "shared-claim"
                mock(patch.object(control, "RETRY_CLAIM", claim))
                retry_args = (directory, old["day"], successor, control.JAN1_MANIFEST)
                records = []
                sealed = []
                for item in directory.glob("*.request"):
                    request = json.loads(item.read_bytes())
                    receipt = json.loads(item.with_suffix(".checkpoint").read_bytes())
                    sealed.append((request["sequence"], scan.digest(request), scan.digest(receipt)))
                    records.append(dict(id=receipt["run"], status="completed", run_attempt=1,
                                        display_title="paired-" + scan.digest(request)))
                mock(patch.object(control, "SEALED_HISTORY", scan.digest(sorted(sealed))))
                mock(patch.object(control, "FINAL_CHECKPOINT", max(sealed)[2]))
                git.side_effect = lambda cmd, **kw: (
                    changes if cmd[1] == "diff" else SHA if cmd[-1] == successor + "^1" else control.JAN1_MAIN)
                preflight.return_value = 476519700
                api.reset_mock()
                listing = dict(total_count=27, workflow_runs=records)
                api.return_value = listing

                def send(size=1, enabled=True):
                    control.dispatch(*retry_args, control.WORKFLOW_SHA256, old["day"], size, retry_plugin=enabled)

                for size, enabled in ((1, False), (2, True)):
                    with self.assertRaises(ValueError):
                        send(size, enabled)
                for key in ("SEALED_HISTORY", "FINAL_CHECKPOINT"):
                    with patch.object(control, key, "0" * 64), self.assertRaises(ValueError):
                        send()
                api.assert_not_called()
                with patch.object(control, "api", return_value=listing | dict(total_count=28)), self.assertRaises(ValueError):
                    send()
                retry = old | dict(main=successor, sequence=27, pins=[control.PLUGIN])
                saved = directory / f"paired-{old['day']}-{scan.digest(retry)}.request"
                cp = saved.with_suffix(".checkpoint")

                def lost_response(url, payload=None):
                    if payload is None:
                        return listing
                    self.assertEqual(json.loads(payload["inputs"]["batch"]), retry)
                    raise TimeoutError

                api.side_effect = lost_response
                with self.assertRaises(TimeoutError):
                    send()
                self.assertEqual(saved.read_text(), scan.encode(retry))
                with self.assertRaises(ValueError):
                    send()
                self.assertEqual(api.call_count, 3)
                self.assertEqual(claim.read_text(), scan.digest(retry))
                # Simulate another ledger copy with no retry and a stale run list.
                saved.unlink()
                with self.assertRaises(FileExistsError):
                    send()
                self.assertFalse(saved.exists())
                saved.write_text(scan.encode(retry))
                self.assertEqual(api.call_count, 5)
                with patch.object(scan.dt, "datetime", wraps=scan.dt.datetime) as clock:
                    clock.now.return_value = clock.fromisoformat("2027-01-01T14:00:00+00:00")
                    complete = success(retry, 27)
                for change in (dict(partial=True), dict(lines=[]), dict(lines=complete["lines"][:1]),
                               dict(run=1), dict(lines=complete["lines"] * 2)):
                    cp.write_text(scan.encode(complete | change))
                    with self.assertRaises(ValueError):
                        send()
                cp.unlink()
                run = dict(id=27, status="completed", conclusion="success", run_attempt=1,
                           actor=ACTOR, triggering_actor=ACTOR, head_branch="main", head_sha=successor,
                           display_title="paired-" + scan.digest(retry), workflow_id=476519700,
                           path=scan.WORKFLOW, event="workflow_dispatch",
                           run_started_at="2027-01-01T13:59:00Z", updated_at="2027-01-01T14:01:00Z")
                responses = {
                    control.FLOW + "/runs?per_page=100": dict(total_count=28, workflow_runs=records + [run]),
                    control.API + "/actions/runs/27": run,
                    control.API: REPO,
                    control.API + "/commits/" + successor: COMMIT | dict(sha=successor),
                }
                check_git = git.side_effect
                git.side_effect = lambda cmd, **kw: ("\n".join(complete["lines"]) if cmd[0] == "gh"
                                                     else check_git(cmd, **kw))
                with patch.object(control, "api", side_effect=responses.__getitem__):
                    for change in (dict(conclusion="failure"), dict(run_attempt=2), dict(workflow_id=99)):
                        with patch.dict(run, change), self.assertRaises(ValueError):
                            control.collect(saved, 27)
                        self.assertFalse(cp.exists())
                    with patch.dict(run, conclusion="failure"), self.assertRaises(ValueError):
                        send()
                    control.collect(saved, 27)
                    with self.assertRaises(ValueError):
                        control.collect(saved, 27)
                self.assertEqual(json.loads(cp.read_bytes()), complete)
                self.assertEqual(control.remaining(*retry_args), [])
                with self.assertRaises(ValueError):
                    send()
                self.assertEqual(api.call_count, 5)

    def test_untrusted_manifest_and_expired_cost_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/"SHA256SUMS").write_text("different")
            with self.assertRaises(ValueError):
                control.pending(directory, REQUEST["day"], "0"*64)
            with self.assertRaises(ValueError):
                control.preflight(SHA, "", "2000-01-01")

    def test_sandbox_diagnostic_channel(self):
        for code, payload, expected, reason in (
                (1, b"failed archive\n", "archive", None),
                (1, b"failed archive pax-comment\n", "archive", "pax-comment"),
                (1, b"failed archive private-secret\n", "sandbox-process", "exit-error"),
                (1, b"failed archive pax-comment extra\n", "sandbox-process", "exit-error"),
                (1, b"failed archive\nprivate", "sandbox-process", "exit-error"),
                (124, b"failed archive\n", "sandbox-process", "timeout"),
                (-9, b"", "sandbox-process", "signal"),
                (127, b"", "sandbox-process", "exec-error"),
                (1, b"", "sandbox-process", "exit-error"),
                (1, b"failed SOLPQ1 private\n", "sandbox-process", "exit-error"),
                (0, b"failed archive\n", "sandbox-output", "malformed"),
                (0, b"x" * 12002, "sandbox-output", "oversized"),
                (1, scan.encode(DATA).encode(), "sandbox-process", "exit-error"),
                (0, scan.encode(DATA).encode(), None, None)):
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

            with self.subTest(code=code, expected=expected, reason=reason), \
                    patch.object(scan.subprocess, "run", child):
                if expected:
                    with self.assertRaises(scan.StageError) as caught:
                        scan.isolated(NAMES[0], SHA, "archive", "trusted")
                    self.assertEqual(caught.exception.args, (expected,))
                    self.assertEqual(caught.exception.reason, reason)
                else:
                    self.assertEqual(scan.isolated(NAMES[0], SHA, "archive", "trusted"), DATA)

    def test_failure_logs_are_fixed_and_no_receipt(self):
        for error, label in ((RuntimeError("private"), "unknown"),
                             (scan.StageError("private"), "unknown"),
                             (scan.StageError("private", "max-filesize"), "unknown"),
                             (scan.StageError("pq-extraction"), "pq-extraction"),
                             (scan.StageError("fetch", "max-filesize"), "fetch: max-filesize"),
                             (scan.StageError("fetch", "private-secret"), "fetch")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), patch.object(scan, "run", side_effect=error), \
                    self.assertRaises(SystemExit) as caught:
                scan.main()
            self.assertEqual(buf.getvalue(), "")
            self.assertEqual(caught.exception.code,
                             f"Source batch incomplete ({label}). Preserve verified checkpoints only.")
        self.assertEqual(
            scan.extract_diagnostic("noise\nSource batch incomplete (fetch: max-filesize). Preserve verified checkpoints only.\n"),
            "Source batch incomplete (fetch: max-filesize). Preserve verified checkpoints only.",
        )
        self.assertEqual(
            scan.extract_diagnostic("Source batch incomplete (fetch). Preserve verified checkpoints only."),
            "Source batch incomplete (fetch). Preserve verified checkpoints only.",
        )
        self.assertIsNone(
            scan.extract_diagnostic("Source batch incomplete (fetch: private-secret). Preserve verified checkpoints only.")
        )
        self.assertIsNone(
            scan.extract_diagnostic("Source batch incomplete (private: max-filesize). Preserve verified checkpoints only.")
        )

    def test_parser_refuses_wrong_identity_or_network(self):
        for uid, euid, devices, expected in (
                (0, 65534, [(1, "lo")], "identity"),
                (65534, 0, [(1, "lo")], "identity"),
                (65534, 65534, [(1, "lo"), (2, "eth0")], "network")):
            buf = io.StringIO()
            with patch("resource.setrlimit"), patch("os.getuid", return_value=uid), \
                    patch("os.getgid", return_value=65534), patch("os.geteuid", return_value=euid), \
                    patch("os.getegid", return_value=65534), patch("socket.if_nameindex", return_value=devices), \
                    patch.object(scan, "select") as select, contextlib.redirect_stdout(buf), \
                    self.assertRaises(SystemExit) as caught:
                scan.parse()
            self.assertEqual(caught.exception.code, 1)
            select.assert_not_called()
            self.assertEqual(buf.getvalue(), f"failed sandbox-check {expected}\n")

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

    def test_fetch_bounds_and_sanitized_diagnostics(self):
        self.assertGreaterEqual(scan.FETCH_MAX_BYTES, 512 * scan.MIB)
        self.assertEqual(scan.FETCH_TIMEOUT_SEC, 180)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "source.gz"
            seen_urls = []

            def ok_curl(args, **kwargs):
                self.assertEqual(args[args.index("--max-filesize") + 1], str(scan.FETCH_MAX_BYTES))
                self.assertEqual(args[args.index("--max-time") + 1], str(scan.FETCH_TIMEOUT_SEC))
                self.assertEqual(args[args.index("-w") + 1], "%{http_code}")
                self.assertEqual(kwargs["env"], {"PATH": "/usr/bin:/bin"})
                self.assertEqual(kwargs["stderr"], scan.subprocess.DEVNULL)
                seen_urls.append(args[-1])
                dest.write_bytes(b"ok")
                return scan.subprocess.CompletedProcess(args, 0, stdout=b"200")

            with patch.object(scan.subprocess, "run", side_effect=ok_curl):
                scan.fetch("solana-foundation/anchor", SHA, dest)
                scan.fetch("jup-ag/plugin", SHA, dest)
            self.assertEqual(seen_urls, [
                f"https://codeload.github.com/otter-sec/anchor/tar.gz/{SHA}",
                f"https://codeload.github.com/jup-ag/plugin/tar.gz/{SHA}",
            ])

            cases = (
                (0, b"200", 0, "empty"),
                (0, b"200", 129, "max-filesize"),
                (0, b"302", 10, "http-error"),
                (0, b"204", 10, "http-error"),
                (0, b"bad", 10, "http-error"),
                (63, b"200", 10, "max-filesize"),
                (56, b"200", 128, "max-filesize"),
                (56, b"404", 0, "http-404"),
                (56, b"503", 0, "http-5xx"),
                (56, b"200", 64, "transport"),
                (28, b"000", 0, "timeout"),
                (22, b"404", 0, "http-404"),
                (22, b"403", 0, "http-403"),
                (22, b"429", 0, "http-429"),
                (22, b"503", 0, "http-5xx"),
                (22, b"418", 0, "http-4xx"),
                (22, b"private-token", 0, "http-error"),
                (6, b"000", 0, "connect"),
                (60, b"000", 0, "tls"),
                (23, b"200", 0, "write-error"),
                (99, b"000", 0, "curl-error"),
            )
            with patch.object(scan, "FETCH_MAX_BYTES", 128):
                for code, http_code, size, expected in cases:
                    def fail_curl(args, **kwargs):
                        dest.write_bytes(b"x" * size)
                        return scan.subprocess.CompletedProcess(args, code, stdout=http_code)

                    with self.subTest(code=code, http_code=http_code, size=size), \
                            patch.object(scan.subprocess, "run", side_effect=fail_curl), \
                            self.assertRaises(scan.StageError) as caught:
                        with scan.stage("fetch"):
                            scan.fetch("jup-ag/plugin", SHA, dest)
                    self.assertEqual(caught.exception.args, ("fetch",))
                    self.assertEqual(caught.exception.reason, expected)

                with patch.object(scan.subprocess, "run",
                                  side_effect=scan.subprocess.TimeoutExpired("curl", 1)), \
                        self.assertRaises(scan.StageError) as caught:
                    with scan.stage("fetch"):
                        scan.fetch("jup-ag/plugin", SHA, dest)
                self.assertEqual(caught.exception.args, ("fetch",))
                self.assertEqual(caught.exception.reason, "timeout")

    def test_archive_stream_vs_extracted_limits_and_reasons(self):
        self.assertGreaterEqual(scan.ARCHIVE_MAX_STREAM_BYTES, 4096 * scan.MIB)
        self.assertLessEqual(scan.ARCHIVE_MAX_EXTRACTED_BYTES, 512 * scan.MIB)

        def write_tar(path, members, *, comment=SHA, prefix="plugin-" + SHA):
            with tarfile.open(path, "w:gz", pax_headers={"comment": comment}) as archive:
                for rel, payload in members:
                    item = tarfile.TarInfo(f"{prefix}/{rel}")
                    item.size = len(payload)
                    archive.addfile(item, io.BytesIO(payload))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "plugin.tar.gz"
            # Large skipped source maps exceed ARCHIVE_MAX_EXTRACTED_BYTES but fit within
            # ARCHIVE_MAX_STREAM_BYTES, while materialized source stays well below both caps.
            write_tar(archive, [
                ("public/main-3.4.0-app.js.map", b"m" * 600),
                ("src/data/UltraSwapService.ts", b"export const ok = 1;\n"),
                ("package.json", b"{}"),
            ])
            out = root / "ok"
            out.mkdir()
            with patch.object(scan, "ARCHIVE_MAX_STREAM_BYTES", 1024), \
                    patch.object(scan, "ARCHIVE_MAX_EXTRACTED_BYTES", 256):
                scan.select(archive, out, "jup-ag/plugin", SHA)
            self.assertTrue((out / "src/data/UltraSwapService.ts").is_file())
            self.assertTrue((out / "package.json").is_file())
            self.assertFalse((out / "public/main-3.4.0-app.js.map").exists())

            # Negative control: stream total exceeding ARCHIVE_MAX_STREAM_BYTES fails closed.
            with patch.object(scan, "ARCHIVE_MAX_STREAM_BYTES", 500), \
                    self.assertRaises(scan.StageError) as caught:
                with scan.stage("archive"):
                    scan.select(archive, root / "s1", "jup-ag/plugin", SHA)
            self.assertEqual(caught.exception.args, ("archive",))
            self.assertEqual(caught.exception.reason, "stream-limit")

            # Negative control: extracted source exceeding ARCHIVE_MAX_EXTRACTED_BYTES fails closed.
            with patch.object(scan, "ARCHIVE_MAX_STREAM_BYTES", 2048), \
                    patch.object(scan, "ARCHIVE_MAX_EXTRACTED_BYTES", 10), \
                    self.assertRaises(scan.StageError) as caught:
                with scan.stage("archive"):
                    scan.select(archive, root / "s2", "jup-ag/plugin", SHA)
            self.assertEqual(caught.exception.args, ("archive",))
            self.assertEqual(caught.exception.reason, "extracted-limit")

            # Negative controls for pax comment, prefix, member limit, manifest limit,
            # duplicate path, missing SOLANA_PATHS, and corrupt gzip bytes.
            write_tar(root / "bad_comment.tar.gz", [("lib.rs", b"x")], comment="b" * 40)
            write_tar(root / "bad_prefix.tar.gz", [("lib.rs", b"x")], prefix="other-deadbeef")
            write_tar(root / "dup.tar.gz", [("lib.rs", b"x"), ("lib.rs", b"y")])
            write_tar(root / "big_manifest.tar.gz", [("package.json", b"x" * 20)])
            write_tar(root / "missing_path.tar.gz", [("other/lib.rs", b"x")])
            (root / "corrupt.tar.gz").write_bytes(b"not-a-gzip")

            for fname, repo_name, patches, expected in (
                    ("bad_comment.tar.gz", "test", {}, "pax-comment"),
                    ("bad_prefix.tar.gz", "test", {}, "prefix-mismatch"),
                    ("dup.tar.gz", "test", {"ARCHIVE_MAX_MEMBERS": 1}, "member-limit"),
                    ("dup.tar.gz", "test", {}, "duplicate-path"),
                    ("big_manifest.tar.gz", "test", {"MANIFEST_MAX_BYTES": 10}, "manifest-limit"),
                    ("missing_path.tar.gz", "BitGo/BitGoJS", {}, "missing-path"),
                    ("corrupt.tar.gz", "test", {}, "corrupt")):
                with self.subTest(fname=fname, expected=expected), contextlib.ExitStack() as stack:
                    for key, value in patches.items():
                        stack.enter_context(patch.object(scan, key, value))
                    target = root / f"out-{fname}-{expected}"
                    target.mkdir()
                    with self.assertRaises(scan.StageError) as caught:
                        with scan.stage("archive"):
                            scan.select(root / fname, target, repo_name, SHA)
                self.assertEqual(caught.exception.args, ("archive",))
                self.assertEqual(caught.exception.reason, expected)

    def test_daily_single_repo_failure_does_not_starve_other_pins(self):
        day = "2027-01-02"
        pins = [[name, SHA] for name in list(scan.ITEMS)[:4]]
        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            directory = Path(tmp)
            mock = stack.enter_context
            mock(patch.object(control, "pending", side_effect=lambda *_: [p[:] for p in pins]))
            mock(patch.object(control, "preflight", return_value=476519700))
            api = mock(patch.object(control, "api", return_value={"workflow_runs": []}))
            mock(contextlib.redirect_stdout(io.StringIO()))

            def emit_lines(req, count=None):
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    scan.emit(req, lambda *_: DATA)
                lines = buf.getvalue().splitlines()
                return lines if count is None else lines[:count]

            args = (directory, day, SHA, "d" * 64)
            # Sequence 0 dispatches [pins[0], pins[1]]; pins[1] fails at fetch.
            control.dispatch(*args, control.WORKFLOW_SHA256, day, 2)
            req0 = json.loads(api.call_args.args[1]["inputs"]["batch"])
            self.assertEqual(req0["pins"], pins[:2])
            path0 = directory / f"paired-{day}-{scan.digest(req0)}.request"
            run0 = dict(id=100, status="completed", conclusion="failure", run_attempt=1,
                        actor=ACTOR, triggering_actor=ACTOR, head_branch="main", head_sha=SHA,
                        display_title="paired-" + scan.digest(req0), workflow_id=476519700,
                        path=scan.WORKFLOW, event="workflow_dispatch",
                        run_started_at="2027-01-02T08:00:00Z", updated_at="2027-01-02T08:10:00Z")
            with patch.object(scan.dt, "datetime", wraps=scan.dt.datetime) as clock:
                clock.now.return_value = clock.fromisoformat("2027-01-02T08:01:00+00:00")
                partial_lines = emit_lines(req0, count=1)
            fake_log = "\n".join([
                "prefix " + partial_lines[0],
                "Source batch incomplete (fetch: http-5xx). Preserve verified checkpoints only.",
            ])
            collect_responses = {
                control.API + "/actions/runs/100": run0,
                control.API: REPO,
                control.API + "/commits/" + SHA: COMMIT,
            }
            err = io.StringIO()
            with patch.object(control, "api", side_effect=collect_responses.__getitem__), \
                    patch.object(control.subprocess, "check_output", return_value=fake_log), \
                    contextlib.redirect_stderr(err):
                control.collect(path0, 100)
            self.assertEqual(
                err.getvalue().strip(),
                "Source batch incomplete (fetch: http-5xx). Preserve verified checkpoints only.",
            )
            # Honest accounting: failed pins[1] remains in plan, and --retry-failed
            # refuses while untried pins still remain.
            self.assertEqual(control.remaining(*args), pins[1:])
            with self.assertRaises(ValueError):
                control.dispatch(*args, control.WORKFLOW_SHA256, day, 1, retry_failed=True)

            # Sequence 1 skips previously-failed pins[1] and advances through untried pins[2:4].
            # Suppose pins[3] also fails so two failed pins remain.
            control.dispatch(*args, control.WORKFLOW_SHA256, day, 2)
            req1 = json.loads(api.call_args.args[1]["inputs"]["batch"])
            self.assertEqual(req1["sequence"], 1)
            self.assertEqual(req1["pins"], pins[2:4])
            path1 = directory / f"paired-{day}-{scan.digest(req1)}.request"
            path1.with_suffix(".checkpoint").write_text(
                scan.encode(dict(run=101, partial=True, lines=emit_lines(req1, count=1)))
            )

            # Only failed pins[1] and pins[3] remain: reconcile stays fail-closed and normal dispatch refuses blind retries.
            self.assertEqual(control.remaining(*args), [pins[1], pins[3]])
            with self.assertRaises(ValueError):
                control.reconcile(*args)
            with self.assertRaises(ValueError):
                control.dispatch(*args, control.WORKFLOW_SHA256, day, 1)
            with self.assertRaises(ValueError):
                control.dispatch(*args, control.WORKFLOW_SHA256, day, 2, retry_failed=True)
            with self.assertRaises(ValueError):
                control.dispatch(*args, control.WORKFLOW_SHA256, day, 1, retry_plugin=True, retry_failed=True)

            # Explicit size-1 --retry-failed tries pins[1]; if it fails again, least-attempted pins[3] runs next.
            control.dispatch(*args, control.WORKFLOW_SHA256, day, 1, retry_failed=True)
            req2 = json.loads(api.call_args.args[1]["inputs"]["batch"])
            self.assertEqual(req2["sequence"], 2)
            self.assertEqual(req2["pins"], [pins[1]])
            path2 = directory / f"paired-{day}-{scan.digest(req2)}.request"
            path2.with_suffix(".checkpoint").write_text(
                scan.encode(dict(run=102, partial=True, lines=[]))
            )

            control.dispatch(*args, control.WORKFLOW_SHA256, day, 1, retry_failed=True)
            req3 = json.loads(api.call_args.args[1]["inputs"]["batch"])
            self.assertEqual(req3["sequence"], 3)
            self.assertEqual(req3["pins"], [pins[3]])
            path3 = directory / f"paired-{day}-{scan.digest(req3)}.request"
            path3.with_suffix(".checkpoint").write_text(
                scan.encode(dict(run=103, partial=False, lines=emit_lines(req3)))
            )

            # Retrying pins[1] once more and succeeding clears remaining().
            control.dispatch(*args, control.WORKFLOW_SHA256, day, 1, retry_failed=True)
            req4 = json.loads(api.call_args.args[1]["inputs"]["batch"])
            self.assertEqual(req4["sequence"], 4)
            self.assertEqual(req4["pins"], [pins[1]])
            path4 = directory / f"paired-{day}-{scan.digest(req4)}.request"
            path4.with_suffix(".checkpoint").write_text(
                scan.encode(dict(run=104, partial=False, lines=emit_lines(req4)))
            )
            self.assertEqual(control.remaining(*args), [])

    def test_partial_checkpoint_with_complete_rows_does_not_raise(self):
        day = "2027-01-02"
        pins = [[name, SHA] for name in list(scan.ITEMS)[:2]]
        req = dict(day=day, main=SHA, sequence=0, pins=pins)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scan.emit(req, lambda *_: DATA)
        complete_lines = buf.getvalue().splitlines()
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(control, "pending", side_effect=lambda *_: [p[:] for p in pins]):
            directory = Path(tmp)
            path = directory / f"paired-{day}-{scan.digest(req)}.request"
            path.write_text(scan.encode(req))
            # Post-step failure: conclusion != success (partial=True), yet all rows + trailer printed.
            path.with_suffix(".checkpoint").write_text(
                scan.encode(dict(run=200, partial=True, lines=complete_lines))
            )
            failed = {}
            self.assertEqual(control.remaining(directory, day, SHA, "d" * 64, failed=failed), [])
            self.assertEqual(failed, {})

    def test_analyze_failure_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "src/lib.ts").write_text("export const x = 1;\n", encoding="utf-8")
            with self.assertRaises(scan.StageError) as caught:
                scan.analyze(root, "jup-ag/plugin", SHA, "/nonexistent")
            self.assertEqual(caught.exception.args, ("constellation",))
            self.assertEqual(caught.exception.reason, "missing-sender")

            (root / "src/data").mkdir()
            (root / "src/data/UltraSwapService.ts").write_text("export const ok = 1;\n", encoding="utf-8")
            for err, expected in ((RuntimeError("boom"), "extractor-failed"),
                                  (ValueError("diff"), "mismatch")):
                with self.subTest(expected=expected), \
                        patch.object(scan, "verify_sources", side_effect=err), \
                        self.assertRaises(scan.StageError) as caught:
                    scan.analyze(root, "jup-ag/plugin", SHA, "/nonexistent")
                self.assertEqual(caught.exception.args, ("pq-extraction",))
                self.assertEqual(caught.exception.reason, expected)
