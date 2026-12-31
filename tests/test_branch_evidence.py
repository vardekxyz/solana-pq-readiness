import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import branch_evidence as b


class BranchEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q", "-b", "main")
        self.git("config", "uploadpack.allowFilter", "true")
        (self.root / "lib.rs").write_text("const PACKET_DATA_SIZE: usize = 1232;")
        self.base = self.commit()
        self.git("checkout", "-qb", "feature/no-keywords")
        (self.root / "lib.rs").write_text("fn parse() {}\nstruct TransactionV2 {}")
        (self.root / "Cargo.toml").write_text('[dependencies]\nml-dsa = "0.1"')
        self.pq = self.commit()
        self.git("checkout", "-q", "main")
        self.rows = [{"repo": "org/project", "head_sha": self.base}]
        self.end = time.monotonic() + 60
        mock = patch.object(b, "url", return_value=self.root.as_uri())
        mock.start()
        self.addCleanup(mock.stop)

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            cwd=self.root,
            env=b.ENV,
            text=True,
        ).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "test")
        return self.git("rev-parse", "HEAD")

    def test_all_refs_then_add_move_delete_share_and_change_list(self):
        for i in range(101):
            self.git("branch", f"alias-{i}")
        first = b.refresh(self.rows, {}, self.end)
        item = first["repos"]["org/project"]
        self.assertEqual(item["default"], "main")
        self.assertEqual(len(item["refs"]), 103)
        self.assertEqual(set(first["heads"]), {self.base, self.pq})
        self.assertEqual(set(first["heads"][self.base]["hits"]), {"source.legacy_size"})
        self.assertEqual(
            first["heads"][self.pq]["hits"],
            {"source.v2": ("lib.rs", 2), "manifest.pq": ("Cargo.toml", 2)},
        )
        self.git("branch", "-D", "alias-0")
        self.git("branch", "new", self.pq)
        (self.root / "lib.rs").write_text("const MAX_TRANSACTION_SIZE: usize = 12_288;")
        moved = self.commit()
        self.rows.append({"repo": "org/second", "head_sha": moved})
        with patch.object(b, "scan", wraps=b.scan) as reader:
            second = b.refresh(
                self.rows, json.loads(json.dumps(first)), self.end, reader=reader
            )
            reader.assert_called_once_with("org/project", {moved}, self.end)
        refs = second["repos"]["org/second"]["refs"]
        self.assertNotIn("alias-0", refs)
        self.assertEqual(refs["new"], self.pq)
        self.assertEqual(refs["main"], moved)
        self.assertIn("source.expanded", second["heads"][moved]["hits"])
        self.assertIn("206/206", b.summary(second))

    def test_partial_is_retried_and_rules_invalidate(self):
        (self.root / "other.ts").write_bytes(b"\x00")
        changed = self.commit()
        first = b.refresh(self.rows, {}, self.end)
        self.assertEqual(first["heads"][changed]["missing"], ["other.ts"])
        self.assertIn("1 partial", b.summary(first))
        with patch.object(b, "scan", return_value=[]) as reader:
            retry = b.refresh(self.rows, first, self.end, reader=reader)
            reader.assert_called_once_with("org/project", {changed}, self.end)
            self.assertIn("1 unchecked", b.summary(retry))
            first["version"] = "old"
            b.refresh(self.rows, first, self.end, reader=reader)
            self.assertEqual(reader.call_args.args[1], {self.pq, changed})

    def test_no_stale_success_when_inaccessible_or_rate_limited(self):
        first = b.refresh(self.rows, {}, self.end)
        error = subprocess.CalledProcessError(1, "git", stderr=b"HTTP 429")
        with patch.object(b, "discover", side_effect=error) as inventory:
            current = b.refresh(self.rows, first, self.end, inventory=inventory)
        self.assertFalse(current["heads"])
        self.assertEqual(current["repos"]["org/project"]["error"], "rate limited")
        self.assertIn("1/1 repositories", b.summary(current))
        self.assertIn("Not checked", b.summary(b.refresh(self.rows, first, 0)))

    def test_same_subtree_under_different_prefixes(self):
        for folder in ("before", "after"):
            if folder == "before":
                (self.root / folder).mkdir()
                (self.root / folder / "test.rs").write_text("struct TransactionV2 {}")
                (self.root / folder / "raw.ts").write_bytes(b"\x00")
                first = self.commit()
                self.git("branch", "old", first)
            else:
                (self.root / "before").rename(self.root / folder)
                second = self.commit()
        result = b.refresh(self.rows, {}, self.end)
        for sha, prefix in ((first, "before"), (second, "after")):
            item = result["heads"][sha]
            self.assertEqual(item["hits"]["source.v2"], (prefix + "/test.rs", 1))
            self.assertEqual(item["missing"], [prefix + "/raw.ts"])

    def test_manual_rescan_retains_snapshot_dependencies_and_branch_job(self):
        workflow = (b.ROOT / ".github/workflows/rescan.yml").read_text()
        self.assertNotIn("cron:", workflow)
        self.assertIn("workflow_dispatch:", workflow)
        self.assertIn("ref: ${{ github.sha }}", workflow)
        scan = workflow.split("  scan:\n", 1)[1].split("  propose:\n", 1)[0]
        verify = scan.index("python3 verification/check.py")
        for dependency in ("python3-numpy", "python3-requests", "python3-yaml"):
            self.assertIn(dependency, scan[:verify])
        self.assertIn("python3 scripts/run_tests.py", scan[verify:])
        job = workflow.split("  branches:\n", 1)[1]
        self.assertIn("python3 scripts/branch_evidence.py", job)
        self.assertIn("::warning::", job)
        self.assertLess(
            job.index("scripts/check_public.py"), job.index("actions/upload-artifact")
        )

    def test_upstream_labels_are_checked_before_export_and_cache(self):
        report = b.refresh(self.rows, {}, self.end)
        item = report["repos"]["org/project"]
        label = "sk-" + "x" * 40
        item["refs"][label] = self.base
        item["default"] = label
        report["heads"][self.base]["missing"] = [label]
        b.guard_names(report)
        self.assertNotIn(label, json.dumps(report))
        self.assertTrue(item["default"].startswith("~redacted-"))
        self.assertEqual(item["refs"][item["default"]], self.base)
        self.assertEqual(len(item["refs"]), 3)

    def test_inaccessible_git_remote_does_not_abort_later_repositories(self):
        rows = [
            {"repo": f"org/{name}", "head_sha": self.base}
            for name in ("first", "archived", "last")
        ]
        absent = (self.root / "absent").as_uri()
        live = self.root.as_uri()
        for stage in ("discovery", "fetch"):
            with self.subTest(stage=stage):

                def inventory(repo, stage=stage):
                    if repo == "org/first":
                        return {"refs": {"main": self.base}, "default": "main"}
                    if repo == "org/archived" and stage == "fetch":
                        return {"refs": {"main": "1" * 40}, "default": "main"}
                    return b.discover(repo)

                with patch.object(
                    b,
                    "url",
                    side_effect=lambda repo: absent if repo == "org/archived" else live,
                ):
                    report = b.refresh(rows, {}, self.end, inventory=inventory)
                failed = report["repos"]["org/archived"]
                self.assertEqual(failed["error"], "CalledProcessError")
                self.assertEqual(len(failed["refs"]), int(stage == "fetch"))
                self.assertEqual(set(report["heads"]), {self.base, self.pq})
                self.assertIn("source.v2", report["heads"][self.pq]["hits"])
                self.assertIn("1/3 repositories", b.summary(report))
                self.assertIn(
                    f"unknown branch counts: {int(stage == 'discovery')}",
                    b.summary(report),
                )
                self.assertNotIn("1" * 40, report["heads"])
                retry = b.refresh(rows, report, self.end)
                self.assertNotIn("error", retry["repos"]["org/archived"])
                self.assertIn("0/3 repositories", b.summary(retry))
        for stderr in ("HTTP 429", b"HTTP 429"):
            error = subprocess.CalledProcessError(1, "git", stderr=stderr)
            self.assertEqual(b.reason(error), "rate limited")

    def test_only_verified_yarn_distribution_is_outside_source_scope(self):
        tool = "yarn-4.1.0.cjs"
        for name in ("client/.yarn/releases", "client/ordinary"):
            folder = self.root / name
            folder.mkdir(parents=True)
            (folder / tool).write_text("class TransactionV2 {}")
            (folder / "helper.ts").write_text("const a = 0;")
        path = self.root / "client/.yarn/releases" / tool
        pin = self.git("hash-object", str(path))
        known = patch.dict(b.YARN_DISTRIBUTIONS, {tool: pin})
        known.start()
        self.addCleanup(known.stop)
        sha = self.commit()
        first = b.refresh(self.rows, {}, self.end)
        head = first["heads"][sha]
        self.assertEqual(head["excluded_yarn_tools"], ["client/.yarn/releases/" + tool])
        self.assertEqual(head["hits"]["source.v2"], ("client/ordinary/" + tool, 1))
        self.assertEqual(head["source"], 4)
        self.assertEqual(head["missing"], [])
        self.assertIn("outside scope across distinct heads: 1", b.summary(first))
        path.write_bytes(b" " * (2**21 + 1) + b"\nclass TransactionV2 {}")
        sha = self.commit()
        with patch.object(b, "recover", return_value=set()):
            partial = b.refresh(self.rows, first, self.end)
        missed = partial["heads"][sha]
        self.assertEqual(missed["excluded_yarn_tools"], [])
        self.assertEqual(missed["missing"], ["client/.yarn/releases/" + tool])
        report = b.refresh(self.rows, partial, self.end)
        checked = report["heads"][sha]
        self.assertEqual(checked["missing"], [])
        self.assertEqual(checked["source"], 5)
        self.assertEqual(
            checked["hits"]["source.v2"], ("client/.yarn/releases/" + tool, 2)
        )
        with patch.object(b, "scan") as reader:
            b.refresh(self.rows, report, self.end, reader=reader)
            reader.assert_not_called()

    def test_selective_recovery_rechecks_shared_large_blobs_and_preserves_partial(self):
        big = b" " * (2**21 + 1) + b"\nclass TransactionV2 {}"
        (self.root / "large.ts").write_bytes(big)
        (self.root / "alias.ts").write_bytes(big)
        first = self.commit()
        self.git("branch", "prior", first)
        (self.root / "large.ts").rename(self.root / "different.ts")
        (self.root / "binary.ts").write_bytes(big + b"\x00")
        (self.root / "pointer.ts").write_text(
            "version https://git-lfs.github.com/spec/v1\n"
        )
        second = self.commit()
        with patch.object(b, "fetch", wraps=b.fetch) as calls:
            report = b.refresh(self.rows, {}, self.end)
        self.assertEqual(calls.call_count, 2)
        self.assertEqual(len(calls.call_args.args[2]), 2)
        self.assertEqual(report["heads"][first]["missing"], [])
        self.assertEqual(report["heads"][first]["source"], 3)
        self.assertEqual(
            report["heads"][second]["missing"], ["binary.ts", "pointer.ts"]
        )
        self.assertEqual(report["heads"][second]["hits"]["source.v2"], ("alias.ts", 2))

        def reject(*args, **kwargs):
            if kwargs.get("objects"):
                raise subprocess.CalledProcessError(1, "git", stderr=b"denied")
            return original(*args, **kwargs)

        original = b.fetch
        with patch.object(b, "fetch", side_effect=reject):
            failed = b.refresh(self.rows, {}, self.end)
        self.assertEqual(failed["heads"][first]["missing"], ["alias.ts", "large.ts"])
        self.assertIn("partial", b.summary(failed))
        self.assertEqual(failed["repos"]["org/project"]["error"], "CalledProcessError")

    def test_recovery_respects_size_disk_and_time_limits(self):
        oid = "a" * 40
        with (
            patch.object(b, "fetch") as fetch,
            patch.object(
                b.subprocess,
                "check_output",
                return_value=f"{oid} blob {65 * 2**20}\n".encode(),
            ),
        ):
            for end, budget in [
                (0, b.Recovery()),
                (self.end, b.Recovery(remaining=0)),
                (self.end, b.Recovery(batches=0)),
            ]:
                self.assertEqual(
                    b.recover(self.root, "org/project", {oid}, end, budget), set()
                )
            fetch.assert_not_called()
            self.assertEqual(
                b.recover(self.root, "org/project", {oid}, self.end, b.Recovery()),
                set(),
            )
            fetch.assert_called_once()
        with (
            patch.object(
                b.shutil, "disk_usage", return_value=unittest.mock.Mock(free=0)
            ),
            self.assertRaises(TimeoutError),
        ):
            b.fetch(self.root, "org/project", {oid}, 60, objects=True)
