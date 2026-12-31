import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts import rescan

ROOT = Path(__file__).resolve().parents[1]
ROWS = {r["repo"]: r for r in json.loads((ROOT / "data/scoreboard.json").read_text())["repos"]}


def done(code, out="", err=""):
    return subprocess.CompletedProcess([], code, out, err)


class RevisionReceipts(unittest.TestCase):
    def test_one_observation_per_lookup_even_on_failure(self):
        pin, other = "a" * 40, "b" * 40
        rows = [
            {"repo": "org/" + name, "default_branch": "release/1.x", "head_sha": pin}
            for name in ("equal", "failed", "different", "unavailable", "unrecorded", "invalid")
        ]
        rows[1]["default_branch"] = "private@example.invalid"
        del rows[4]["head_sha"]
        replies = iter([pin, RuntimeError("private diagnostic"), other, None, other, "invalid response"])
        finished = []

        def observe(row):
            result = next(replies)
            finished.append(datetime.now(timezone.utc))
            if isinstance(result, Exception):
                raise result
            return result

        problems = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            rescan.concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool,
            mock.patch.object(rescan, "head", side_effect=observe) as lookup,
        ):
            path = Path(tmp) / "revisions.json"
            heads = rescan.lookup_heads(pool, rows, problems, path)
            raw = path.read_text()
            receipts = json.loads(raw)
            self.assertEqual(lookup.call_args_list, [mock.call(row) for row in rows])
        self.assertEqual(len(receipts), len(rows))
        self.assertEqual(heads, {"org/equal": pin, "org/different": other,
                                 "org/unavailable": None, "org/unrecorded": other})
        self.assertEqual([r["lookup"] for r in receipts],
                         ["observed", "failed", "observed", "unavailable", "observed", "failed"])
        self.assertEqual([r["comparison"] for r in receipts],
                         ["equal", "unknown", "different", "unknown", "missing_baseline", "unknown"])
        self.assertEqual([r["observed_sha"] for r in receipts], [pin, None, other, None, other, None])
        self.assertIsNone(receipts[4]["recorded_sha"])
        self.assertEqual(receipts[2]["listed_branch"], "release/1.x")
        self.assertEqual(receipts[2]["recorded_sha"], pin)
        self.assertEqual(receipts[2]["repo"], "org/different")
        self.assertNotIn("private", raw + str(problems))
        self.assertNotIn("invalid response", raw)
        self.assertEqual(len(problems), 3)
        for i, receipt in enumerate(receipts):
            stamp = datetime.fromisoformat(receipt["observed_at"])
            self.assertEqual(stamp.utcoffset(), timedelta())
            self.assertGreaterEqual(stamp, finished[i])
            if i + 1 < len(rows):
                self.assertLessEqual(stamp, finished[i + 1])

    def test_invalid_baselines_are_unknown_for_selection(self):
        pin = "b" * 40
        rows = [
            {"repo": f"org/project{i}", "default_branch": "main", "head_sha": recorded}
            for i, recorded in enumerate(("short", 42, ["pin"], None, "a" * 40))
        ]
        problems = []
        with (
            tempfile.TemporaryDirectory() as tmp,
            rescan.concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool,
            mock.patch.object(rescan, "head", return_value=pin) as lookup,
        ):
            path = Path(tmp) / "revisions.json"
            heads = rescan.lookup_heads(pool, rows, problems, path)
            receipts = json.loads(path.read_text())
        self.assertEqual(lookup.call_count, len(rows))
        self.assertEqual(len(problems), 4)
        self.assertEqual([r["recorded_sha"] for r in receipts], [None] * 4 + ["a" * 40])
        self.assertEqual([r["comparison"] for r in receipts], ["missing_baseline"] * 4 + ["different"])
        self.assertEqual([rescan._different(r, heads[r["repo"]]) for r in rows], [False] * 4 + [True])
        self.assertFalse(rescan._different(rows[-1], None))

    def test_interrupted_receipt_does_not_publish_partial_file(self):
        row = ROWS["anza-xyz/kit"]
        with (
            tempfile.TemporaryDirectory() as tmp,
            rescan.concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool,
            mock.patch.object(rescan, "head", return_value=row["head_sha"]) as lookup,
        ):
            path = Path(tmp) / "revisions.json"

            def interrupt(records, stream, **kwargs):
                self.assertEqual(Path(stream.name).parent, path.parent)
                self.assertNotEqual(Path(stream.name), path)
                stream.write("[{")
                stream.flush()
                self.assertFalse(path.exists())
                raise OSError("interrupted")

            with mock.patch.object(rescan.json, "dump", interrupt):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    rescan.lookup_heads(pool, [row], [], path)
            self.assertEqual(list(path.parent.iterdir()), [])
            lookup.assert_called_once_with(row)

    def test_proposal_recovery_pins_are_available_before_pr_creation(self):
        env = {"GITHUB_RUN_ID": "123", "GITHUB_REPOSITORY": "example/index"}
        with mock.patch.dict("os.environ", env, clear=True):
            text = rescan.report([], [], [], [], 1, 6)
        self.assertIn("https://github.com/example/index/actions/runs/123", text)
        self.assertNotIn("do not run", text)
        workflow = (ROOT / ".github/workflows/rescan.yml").read_text()
        proposal = workflow.split("  propose:", 1)[1]
        lease = 'git push --quiet --force-with-lease="refs/heads/$BRANCH:$previous"'
        self.assertIn('test "$(git rev-parse FETCH_HEAD)" = "$previous"', proposal)
        summary = proposal.split(lease, 1)[1].split("number=$(gh pr list", 1)[0]
        self.assertIn("git rev-parse HEAD^", summary)
        self.assertIn("git rev-parse HEAD^{tree}", summary)
        self.assertIn("compare/$base...$snapshot", summary)
        self.assertIn('>> "$GITHUB_STEP_SUMMARY"', summary)
        self.assertNotIn("GH_TOKEN", summary)
        self.assertIn("### Recover a rescan snapshot", (ROOT / "README.md").read_text())

    def test_report_and_artifact_boundaries(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            text = rescan.report([], [], [], [], 1, 6)
        self.assertIn("1 of 6", text)
        self.assertIn("different", text)
        self.assertNotIn("newer", text)
        self.assertNotIn("revisions.json", text)
        workflow = (ROOT / ".github/workflows/rescan.yml").read_text()
        scan, propose = workflow.split("  propose:", 1)
        self.assertIn('mktemp -d "$RUNNER_TEMP/lookup.XXXXXXXX"', scan)
        self.assertIn('--revision-receipts "$receipt"\n          test -s "$receipt"', scan)
        self.assertIn('if test "$LOOKUP_RESULT" = success; then\n            test -s "$RECEIPT"', scan)
        self.assertIn('cp "$RECEIPT" "$RUNNER_TEMP/rescan/revisions.json"', scan)
        self.assertIn("|| steps.lookup.outputs.receipt }}", scan)
        self.assertIn("if-no-files-found: error", scan)
        self.assertLess(scan.index('--export "$RECEIPT"'),
                        scan.index("uses: actions/upload-artifact"))
        self.assertIn("steps.receipts.outputs.checked == 'true'", scan)
        self.assertNotIn("revisions.json", propose)


class RescanTest(unittest.TestCase):
    def test_only_a_changed_result_counts(self):
        old = {"checks": {"wire_limit": {"status": "PARTIAL", "points": 10, "evidence": ["a"]}}}
        self.assertEqual(rescan.changes(old, {"checks": {"wire_limit": {"status": "PARTIAL", "points": 10, "evidence": []}}}), [])
        self.assertEqual(
            rescan.changes(old, {"checks": {"wire_limit": {"status": "FAIL", "points": 0}}}), ["wire_limit: PARTIAL to FAIL"]
        )

    def test_new_or_removed_sending_code_counts_as_a_change(self):
        checks = {"checks": {"routing": {"status": "UNOBSERVED", "points": 0}}}
        silent = {**checks, "no_client": True}
        self.assertEqual(rescan.changes(silent, checks), ["sending code: none to found"])
        self.assertEqual(rescan.changes(checks, silent), ["sending code: found to none"])
        self.assertEqual(rescan.changes(silent, silent), [])

    def test_a_network_failure_is_not_a_missing_repository(self):
        row = ROWS["anza-xyz/kit"]
        for reply, expected in (
            (done(0, "abc123\trefs/heads/main\n"), "abc123"),
            (done(0), None),
            (done(128, err="fatal: could not read Username for 'https://github.com'"), None),
        ):
            with mock.patch.object(rescan.subprocess, "run", return_value=reply):
                self.assertEqual(rescan.head(row), expected)
        with mock.patch.object(rescan.subprocess, "run", return_value=done(128, err="Could not resolve host")):
            self.assertRaises(RuntimeError, rescan.head, row)

    def test_only_stable_newer_releases_need_a_retest(self):
        self.assertTrue(rescan.newer("8.10.0", "8.9.0"))
        for latest, tested in (("8.7.0", "8.7.0"), ("8.6.0", "8.7.0"), ("9.0.0-rc.1", "8.7.0"), ("9.0.0", "b60cf5c0")):
            self.assertFalse(rescan.newer(latest, tested))

    def test_a_new_release_matters_only_to_the_project_that_publishes_it(self):
        with mock.patch.object(rescan, "fetch", return_value={"version": "99.0.0"}):
            self.assertIn("99.0.0 is out", rescan.release(ROWS["solana-foundation/solana-web3.js"]))
            self.assertIsNone(rescan.release(ROWS["solayer-labs/solayer-cli"]))
        packages = [r["runtime_evidence"]["package"] for repo, r in ROWS.items() if "runtime_evidence" in r and repo not in rescan.LOCKED]
        npm = [p for p in packages if p.startswith("@")]
        self.assertEqual(len(npm), len(set(npm)))

    def test_reads_the_newest_stable_tag(self):
        tags = "".join(f"abc\trefs/tags/{t}\n" for t in ("v26.9.5", "v26.11.5-harmonic", "v26.12.1", "v27.0.0-rc.1", "0.29.0"))
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0, tags)):
            self.assertEqual(rescan.latest_tag("a/b", ""), "26.12.1")
            self.assertEqual(rescan.latest_tag("a/b", "-harmonic"), "26.11.5")
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0)):
            self.assertRaises(RuntimeError, rescan.latest_tag, "a/b", "")

    def test_flags_a_stable_client_release_we_have_not_read(self):
        rule = {"name": "Jito", "repo": "a/b", "release": "4.5.1", "tag_suffix": "-jito"}
        tags = "v5.0.0\nv4.5.2-jito\nv4.5.3-rc.1-jito\nv4.4.9-jito\n"
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0, tags)):
            self.assertIn("Jito 4.5.2 is out", rescan.client_release(rule))
            self.assertIsNone(rescan.client_release({**rule, "release": "4.5.2"}))
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0, "release/v4.5.1-rakurai.0\n")):
            self.assertIn("4.5.1 is out", rescan.client_release({**rule, "release": "4.5.0", "tag_suffix": "-rakurai"}))
            self.assertRaises(RuntimeError, rescan.client_release, rule)
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0, "v4.5.3-jito.1\n")):
            self.assertIn("Jito 4.5.3 is out", rescan.client_release(rule))

    def test_client_release_compares_validator_revision_suffixes_numerically(self):
        rule = {
            "name": "Rakurai",
            "repo": "a/b",
            "release": "4.5.2",
            "revision": 0,
            "tag_suffix": "-rakurai",
        }
        tags = "\n".join(
            (
                "release/v4.5.2-rakurai.0",
                "release/v4.5.2-rakurai.1",
                "release/v4.5.2-rakurai.10",
                "release/v4.5.2-rakurai.11-rc.1",
                "release/v4.5.2-jito.99",
                "release/v4.5.1-rakurai.99",
            )
        )
        with mock.patch.object(
            rescan.subprocess,
            "run",
            return_value=done(0, "release/v4.5.2-rakurai.0\nrelease/v4.5.2-rakurai.11-rc.1\n"),
        ):
            self.assertIsNone(rescan.client_release(rule))
        with mock.patch.object(rescan.subprocess, "run", return_value=done(0, tags)):
            updated = {**rule, "revision": 1}
            notice = rescan.client_release(updated)
        self.assertIn("4.5.2-rakurai.10", notice)
        self.assertIn("Rakurai", notice)

    def test_invalid_validator_revision_fails_before_network_lookup(self):
        for revision in (-1, True, "0", None, 1.5):
            with self.subTest(revision=revision), self.assertRaisesRegex(ValueError, "revision"):
                rescan.client_release({"revision": revision})

    def test_client_release_treats_first_revision_as_new_after_unsuffixed_release(self):
        rule = {"name": "Jito", "repo": "a/b", "release": "4.5.2", "tag_suffix": "-jito"}
        with mock.patch.object(
            rescan.subprocess,
            "run",
            return_value=done(0, "v4.5.2-jito\nv4.5.2-jito.0\n"),
        ):
            notice = rescan.client_release(rule)
        self.assertIn("4.5.2-jito.0", notice)

    def test_every_tagged_project_reports_a_plain_version(self):
        for repo in rescan.TAGS:
            self.assertRegex(ROWS[repo]["runtime_evidence"]["version"], r"^\d+\.\d+\.\d+$")

    def test_finds_library_versions_and_reports_an_upgrade(self):
        def git(*args):
            return subprocess.run(
                ["git", "-C", root, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                check=True, capture_output=True, text=True,
            ).stdout.strip()

        lines = {
            "package.json": '{"dependencies": {"@solana/kit": "^8.6.0", "@solana/kit-plugin": "9.9.9"}}',
            "app/pnpm-lock.yaml": "  '@solana/kit@8.6.1(typescript@5.9.3)':\n",
            "app/package-lock.json": '"node_modules/@solana/kit": {\n  "version": "8.6.2",\n',
            "Cargo.lock": '[[package]]\nname = "solana-transaction"\nversion = "6.0.0"\n\n[[package]]\nname = "solana-transaction-error"\nversion = "9.0.0"\n',
            "Cargo.toml": 'solana-transaction = { version = "5.1.0" }\nmy-solana-transaction = "9.0.0"\n',
            "old/pnpm-lock.yaml": "  /@solana/kit@8.6.3:\n  /@solana/kit@9.0.0-experimental-1:\n",
            "yarn.lock": '"@solana/kit@^8.5.0", "@solana/kit@^8.5.1":\n  version "8.6.4"\n',
            "berry/yarn.lock": '"@solana/kit@npm:^8.5.0":\n  version: 8.6.5\n',
            "min/package.json": '{"@solana/kit": ">=8.4.0"}',
            "go.mod": "\tgithub.com/gagliardetto/solana-go v1.13.0\n",
        }
        with tempfile.TemporaryDirectory() as root:
            git("init", "-q")
            for name, text in lines.items():
                (Path(root) / name).parent.mkdir(exist_ok=True)
                (Path(root) / name).write_text(text)
            git("add", "."), git("commit", "-qm", "a", "--no-gpg-sign")
            old = git("rev-parse", "HEAD")
            for package, expected in (
                ("@solana/kit", {(8, 6, n) for n in range(6)} | {(8, 5, 0), (8, 5, 1), (8, 4, 0)}),
                ("solana-transaction", {(6, 0, 0), (5, 1, 0)}),
                ("solana-go", {(1, 13, 0)}),
                ("@solana/web3.js", set()),
            ):
                self.assertEqual(rescan.library_versions(root, old, package), expected)
            git("remote", "add", "origin", root)
            claim = {"a/b": {"commit": old, "library": {"package": "@solana/kit", "version": "8.6.5"}}}
            with mock.patch.object(rescan, "UNTESTED", claim):
                self.assertIsNone(rescan.library_moved("a/b", root))
                (Path(root) / "package.json").write_text(lines["package.json"].replace("8.6.0", "8.7.0"))
                git("commit", "-qam", "b", "--no-gpg-sign")
                self.assertEqual(rescan.library_moved("A/b", root), "It now uses @solana/kit 8.7.0. We tested 8.6.5")
                self.assertIsNone(rescan.library_moved("c/d", root))

    def test_a_failed_library_lookup_keeps_the_scan(self):
        lost = subprocess.CalledProcessError(128, "git")
        with (
            mock.patch.object(rescan.audit, "score_checkout", return_value={"repo": "a/b"}),
            mock.patch.object(rescan, "verify_sources"),
            mock.patch.object(rescan, "verify_pins"),
            mock.patch.object(rescan, "library_moved", side_effect=lost),
        ):
            row, retest = rescan.scan_pq(None, None)
        self.assertEqual(row["repo"], "a/b")
        self.assertIn("could not be compared", retest)

    def run_main(self, heads, scan, client=lambda rule: None):
        """Run the script on copies of the data with GitHub and the scanner replaced."""
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            for name in ("scoreboard.json", "constellation.json"):
                (data / name).write_bytes((ROOT / "data" / name).read_bytes())
            before = {p.name: p.read_bytes() for p in data.iterdir()}
            saved = []
            with (
                mock.patch.object(rescan.audit, "DATA_DIR", data),
                mock.patch.object(rescan, "FOLLOWUPS", data / "followups.json"),
                mock.patch.object(rescan, "extractor"),
                mock.patch.object(rescan, "head", heads),
                mock.patch.object(rescan, "release", return_value=None),
                mock.patch.object(rescan, "client_release", client),
                mock.patch.object(rescan, "scan_pq", scan),
                mock.patch.object(rescan.constellation, "scan_repo", lambda row, checkouts, binary: row),
                mock.patch.object(rescan.audit, "write_reports", lambda rows, now: saved.append(rows)),
                mock.patch("sys.argv", ["rescan.py", "--report", str(Path(tmp) / "report.md")]),
                mock.patch("builtins.print"),
            ):
                error = None
                try:
                    rescan.main()
                except SystemExit as stop:
                    error = stop
            self.assertEqual({n: (data / n).read_bytes() for n in before}, before)
            followups = data / "followups.json"
            return saved, error, json.loads(followups.read_text()) if followups.exists() else None

    def changed_row(self, repo):
        """The published row at a new commit with one other result."""
        new = json.loads(json.dumps(ROWS[repo]))
        check = new["checks"]["wire_limit"]
        check["status"] = "PARTIAL" if check["status"] == "FAIL" else "FAIL"
        new["head_sha"] = "0" * 40
        return lambda row: "0" * 40 if row["repo"] == repo else row["head_sha"], new

    def test_replaces_one_row_and_keeps_the_rest(self):
        repo = "BitGo/BitGoJS"
        heads, new = self.changed_row(repo)
        saved, error, followups = self.run_main(heads, lambda item, binary: (new, None))
        self.assertEqual((error, followups), (None, []))
        expected = {name: row["head_sha"] for name, row in ROWS.items()} | {repo: "0" * 40}
        self.assertEqual({r["repo"]: r["head_sha"] for r in saved[0]}, expected)

    def test_a_changed_reader_keeps_the_old_row_until_it_is_retested(self):
        repo = "BitGo/BitGoJS"
        heads, new = self.changed_row(repo)
        saved, error, followups = self.run_main(
            heads, lambda item, binary: (new, f"{repo}: reader.ts changed since the V2 test")
        )
        self.assertEqual((saved, error), ([], None))
        self.assertEqual(followups, [{"repo": repo, "reason": "reader.ts changed since the V2 test."}])

    def test_a_row_whose_limit_covers_one_commit_waits_for_a_person(self):
        for claim in ("library_test", "no_reader", "tx_lifecycle"):
            repo = next(name for name, r in ROWS.items() if claim in r)
            heads, new = self.changed_row(repo)
            # A person moved the claim to the new commit, so the row can move too.
            saved, _, followups = self.run_main(heads, lambda item, binary, new=new: (new, None))
            self.assertEqual((len(saved), followups), (1, []))
            # So can a row whose claim a person replaced with a V2 test of its own code.
            tested = {k: v for k, v in new.items() if k != claim} | {"runtime_evidence": {"passed": 4}}
            saved, _, followups = self.run_main(heads, lambda item, binary, new=tested: (new, None))
            self.assertEqual((len(saved), followups), (1, []))
            del new[claim]
            new.pop("untested_reason", None)  # It covers the same commit as the claim.
            saved, error, followups = self.run_main(heads, lambda item, binary, new=new: (new, None))
            self.assertEqual((saved, error), ([], None))
            self.assertEqual([f["repo"] for f in followups], [repo])
            self.assertIn("Read the new code", followups[0]["reason"])

    def test_changed_source_cannot_drop_an_untested_reader_note(self):
        repo = next(name for name, row in ROWS.items()
                    if row.get("untested_reason") and not row.get("library_test") and not row.get("no_reader"))
        heads, new = self.changed_row(repo)
        report = rescan.report([], [(ROWS[repo], ["wire_limit changed"])], [], [], 1, 1)
        self.assertIn("reader test or source review", report)
        self.assertNotIn("The V2 result", report)
        del new["untested_reason"]
        saved, error, followups = self.run_main(heads, lambda item, binary: (new, None))
        self.assertEqual((saved, error), ([], None))
        self.assertEqual([f["repo"] for f in followups], [repo])
        new["untested_reason"] = "Reviewed at the new commit."
        saved, error, followups = self.run_main(heads, lambda item, binary: (new, None))
        self.assertEqual((len(saved), error, followups), (1, None, []))

    def test_a_new_client_release_asks_for_a_person(self):
        client = lambda rule: "Jito 9.9.9 is out." if rule["repo"] == "jito-foundation/jito-solana" else None
        saved, error, followups = self.run_main(lambda row: row["head_sha"], None, client)
        self.assertEqual((saved, error), ([], None))
        self.assertEqual(followups, [{"repo": "jito-foundation/jito-solana", "reason": "Jito 9.9.9 is out."}])

    def test_many_failures_save_nothing(self):
        def offline(row):
            raise RuntimeError("Could not resolve host")

        saved, error, followups = self.run_main(offline, None)
        self.assertIn("Nothing was saved", str(error))
        self.assertEqual((saved, followups), ([], None))

    def _write_freshness_fixture(self, root: Path, timestamps: dict[str, object]) -> None:
        for _name, rel_path, field in rescan.FRESHNESS_DATASETS:
            if rel_path not in timestamps:
                continue
            target = root / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            val = timestamps[rel_path]
            if isinstance(val, str) and val.startswith("RAW:"):
                target.write_text(val[4:], encoding="utf-8")
            elif val is None:
                target.write_text(json.dumps({}), encoding="utf-8")
            else:
                target.write_text(json.dumps({field: val}), encoding="utf-8")

    def test_check_freshness_fresh_and_stale_datasets(self):
        now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._write_freshness_fixture(
                base,
                {
                    "compat/results.json": "2026-12-25T12:00+00:00",
                    "compat/boundaries.json": "2026-12-12T12:00+00:00",  # exactly 14.0 days -> fresh
                    "public/mainnet-exposure.json": "2026-12-12T11:59:00Z",  # > 14 days -> stale
                    "replay/blocks.json": "2026-11-30T12:00:00+00:00",  # 26.0 days -> stale
                    "data/scoreboard.json": "2026-12-26T00:00:00Z",  # 0.5 days -> fresh
                },
            )
            datasets = rescan.check_freshness(base_dir=base, now=now, max_age_days=14)
            by_path = {d["path"]: d for d in datasets}
            self.assertEqual(len(datasets), 5)
            self.assertFalse(by_path["compat/results.json"]["stale"])
            self.assertEqual(by_path["compat/results.json"]["age_days"], 1.0)
            self.assertFalse(by_path["compat/boundaries.json"]["stale"])
            self.assertEqual(by_path["compat/boundaries.json"]["age_days"], 14.0)
            self.assertTrue(by_path["public/mainnet-exposure.json"]["stale"])
            self.assertTrue(by_path["replay/blocks.json"]["stale"])
            self.assertEqual(by_path["replay/blocks.json"]["age_days"], 26.0)
            self.assertFalse(by_path["data/scoreboard.json"]["stale"])
            self.assertEqual(by_path["data/scoreboard.json"]["age_days"], 0.5)

            md = rescan.report([], [], [], [], 0, 10, freshness=datasets, max_age_days=14)
            self.assertIn("### Data freshness", md)
            self.assertIn("public/mainnet-exposure.json", md)
            self.assertIn("replay/blocks.json", md)
            self.assertNotIn("compat/results.json", md)

            fresh_md = rescan.report(
                [], [], [], [], 0, 10, freshness=rescan.check_freshness(base_dir=base, now=now, max_age_days=30), max_age_days=30
            )
            self.assertNotIn("### Data freshness", fresh_md)

    def test_check_freshness_handles_missing_and_malformed_timestamps(self):
        now = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self._write_freshness_fixture(
                base,
                {
                    # compat/results.json omitted -> missing file
                    "compat/boundaries.json": "RAW:{not-json",
                    "public/mainnet-exposure.json": None,  # missing field
                    "replay/blocks.json": "not-a-timestamp",  # malformed
                    "data/scoreboard.json": "2026-12-26T12:00:00Z",  # fresh
                },
            )
            datasets = rescan.check_freshness(base_dir=base, now=now, max_age_days=14)
            by_path = {d["path"]: d for d in datasets}
            self.assertTrue(by_path["compat/results.json"]["stale"])
            self.assertIsNone(by_path["compat/results.json"]["age_days"])
            self.assertIn("missing", by_path["compat/results.json"]["error"])

            self.assertTrue(by_path["compat/boundaries.json"]["stale"])
            self.assertIsNone(by_path["compat/boundaries.json"]["age_days"])
            self.assertIn("unreadable JSON", by_path["compat/boundaries.json"]["error"])

            self.assertTrue(by_path["public/mainnet-exposure.json"]["stale"])
            self.assertIsNone(by_path["public/mainnet-exposure.json"]["age_days"])
            self.assertIn("programs_verified_at_utc", by_path["public/mainnet-exposure.json"]["error"])

            self.assertTrue(by_path["replay/blocks.json"]["stale"])
            self.assertIsNone(by_path["replay/blocks.json"]["age_days"])
            self.assertEqual(by_path["replay/blocks.json"]["timestamp"], "not-a-timestamp")

            self.assertFalse(by_path["data/scoreboard.json"]["stale"])
            self.assertEqual(by_path["data/scoreboard.json"]["age_days"], 0.0)

            md = rescan.report([], [], [], [], 0, 10, freshness=datasets, max_age_days=14)
            self.assertIn("### Data freshness", md)
            self.assertIn("file missing", md)

            with self.assertRaises(ValueError):
                rescan.check_freshness(base_dir=base, now=now, max_age_days=-1)

    def test_cli_check_freshness_json_runs_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            now = datetime.now(timezone.utc)
            fresh_1d = (now - timedelta(days=1)).isoformat()
            fresh_2d = (now - timedelta(days=2)).isoformat()
            stale_25d = (now - timedelta(days=25)).strftime("%Y-%m-%dT%H:%M:%SZ")
            self._write_freshness_fixture(
                base,
                {
                    "compat/results.json": fresh_1d,
                    "compat/boundaries.json": fresh_2d,
                    "public/mainnet-exposure.json": stale_25d,
                    "replay/blocks.json": fresh_2d,
                    "data/scoreboard.json": fresh_1d,
                },
            )
            buf = io.StringIO()
            with (
                mock.patch.object(rescan, "BASE_DIR", base),
                mock.patch.object(rescan, "head", side_effect=AssertionError("network must not be called")),
                mock.patch.object(rescan, "extractor", side_effect=AssertionError("extractor must not be called")),
                redirect_stdout(buf),
            ):
                rc = rescan.main(["--check-freshness", "--max-age-days", "14", "--json"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["max_age_days"], 14)
            self.assertEqual(len(payload["datasets"]), 5)
            self.assertEqual(payload["stale_count"], 1)
            by_path = {d["path"]: d for d in payload["datasets"]}
            self.assertTrue(by_path["public/mainnet-exposure.json"]["stale"])
            for rel in (
                "compat/results.json",
                "compat/boundaries.json",
                "replay/blocks.json",
                "data/scoreboard.json",
            ):
                self.assertFalse(by_path[rel]["stale"])
            for field in ("name", "path", "timestamp", "age_days", "stale"):
                self.assertIn(field, by_path["compat/results.json"])

            # Non-UTF-8 corrupt JSON is caught cleanly as stale rather than raising UnicodeDecodeError.
            (base / "compat/results.json").write_bytes(b"\xff\xfe\x00invalid")
            corrupt = {d["path"]: d for d in rescan.check_freshness(base_dir=base, now=now)}
            self.assertTrue(corrupt["compat/results.json"]["stale"])
            self.assertIn("unreadable JSON", corrupt["compat/results.json"]["error"])

            txt_buf = io.StringIO()
            with mock.patch.object(rescan, "BASE_DIR", base), redirect_stdout(txt_buf):
                rc_txt = rescan.main(["--check-freshness", "--max-age-days", "14"])
            self.assertEqual(rc_txt, 0)
            self.assertIn("SolPQ Data Freshness", txt_buf.getvalue())
            self.assertIn("public/mainnet-exposure.json", txt_buf.getvalue())

            with self.assertRaises(SystemExit) as ctx:
                rescan.main(["--check-freshness", "--max-age-days", "-1"])
            self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
