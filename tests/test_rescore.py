import copy
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from scripts import rescan, rescore
from tests.test_workflows import SHA_PIN_RE, load_yaml

ROOT = Path(__file__).resolve().parents[1]
ROWS = rescore.published()
NOW = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
KEY, OTHER_KEY = "a" * 64, "b" * 64
HEAD = "c" * 40
REPO = "BitGo/BitGoJS"
RUN = "https://github.com/vardekxyz/solana-pq-readiness/actions/runs/1"


def form(repo=REPO, change="_No response_"):
    return (f"### Repository\n\n{repo}\n\n### Release or commit\n\n_No response_\n\n"
            f"### Code that reads a raw transaction\n\n_No response_\n\n### What changed\n\n{change}")


def issue(number=10, body=None, author=1):
    return {"number": number, "body": form() if body is None else body, "user": {"login": f"user{author}", "id": author}}


def comment(number, state, repo=REPO, sha=HEAD, key=KEY, ago=0, login=rescore.BOT, kind="Bot", identity=1, by=1, admitted=None, **extra):
    """One of our answers. "ago" and "admitted" are minutes before NOW."""
    when = None if admitted is None else (NOW - timedelta(minutes=admitted)).isoformat()
    saved = json.dumps({"state": state, "repo": repo, "sha": sha, "key": key, "by": by, "admitted": when} | extra)
    return {"id": identity, "user": {"login": login, "type": kind}, "body": f"<!-- solpq-rescore {saved} -->\n### x",
            "issue_url": f"https://api.github.com/repos/a/b/issues/{number}", "updated_at": (NOW - timedelta(minutes=ago)).isoformat()}


def receipts(*comments):
    return [r for c in comments if (r := rescore.receipt(c, ROWS))]


def decide(request=None, saved=(), head=lambda row: HEAD, manual=False, release=None):
    with mock.patch.object(rescan, "release", **({"side_effect": release} if isinstance(release, Exception) else {"return_value": release})), mock.patch("sys.stderr"):
        return rescore.decide(request or issue(), list(saved), ROWS, KEY, head, NOW, manual)


class FakeGitHub:
    """Issues and comments in memory. Bodies can be edited at any time, as on GitHub."""

    def __init__(self, *issues):
        self.issues, self.comments, self.writes = {i["number"]: i for i in issues}, [], []

    def api(self, path, *args, payload=None):
        if payload is None:
            if path.endswith("comments?per_page=100"):
                number = path.split("/")[4]
                return [[c for c in self.comments if c["issue_url"].endswith("/" + number)]]
            return copy.deepcopy(self.issues[int(path.rsplit("/", 1)[1])])
        self.writes.append(args[1])
        now = datetime.now(timezone.utc).isoformat()
        if "PATCH" in args:
            old = next(c for c in self.comments if c["id"] == int(path.rsplit("/", 1)[1]))
            old.update(body=payload["body"], updated_at=now)
        else:
            self.comments.append(comment(int(path.split("/")[4]), "failed", identity=len(self.comments) + 1)
                                 | {"body": payload["body"], "updated_at": now})
        return {}

    def run(self, command, number, **env):
        """Run one job as the workflow does. Return its exit code and outputs."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"ISSUE": str(number), "GITHUB_REPOSITORY": "a/b", "GITHUB_RUN_ID": "1",
                                         "GITHUB_OUTPUT": str(Path(tmp) / "out"), "GITHUB_STEP_SUMMARY": str(Path(tmp) / "s.md"),
                                         "DECISION": "", "RESULT": "", **env}),
            mock.patch.object(rescore, "api", self.api),
            mock.patch.object(rescore, "saved_receipts", lambda slug, rows, now: receipts(*self.comments)),
            mock.patch.object(rescore, "post", lambda slug, n, body, rows: self.post(n, body)),
            mock.patch.object(rescan, "head", return_value=HEAD),
            mock.patch.object(rescan, "release", return_value=None),
            mock.patch("builtins.print"),
        ):
            code = rescore.main(command.split())
            out = Path(tmp) / "out"
            return code, dict(line.split("=", 1) for line in out.read_text().splitlines()) if out.exists() else {}

    def post(self, number, body, original=rescore.post):
        return original("a/b", number, body, ROWS, self.api, lambda delay: None)


def fresh(index="pq", repo=REPO, move=None, **changes):
    row = copy.deepcopy(ROWS[index][repo.lower()])
    row["head_sha"] = HEAD
    if move:
        check = row["checks"][move]
        check["status"], check["points"] = ("FAIL", 0) if check["status"] != "FAIL" else ("PASS", 20)
    row.update(changes)
    return row


def run_scan(pq=None, con=None, retest=None, release=None, repo=REPO, sha=HEAD):
    def returned(value):
        return {"side_effect": value} if isinstance(value, Exception) else {"return_value": value}

    con = con or fresh("constellation", repo)
    pq = pq or fresh("pq", repo)
    with (
        mock.patch.object(rescan, "extractor"),
        mock.patch.object(rescan, "scan_pq", **returned(pq if isinstance(pq, Exception) else (pq, retest))) as pq_scan,
        mock.patch.object(rescan.constellation, "scan_repo", **returned(con)) as con_scan,
        mock.patch.object(rescan, "release", **returned(release)),
        mock.patch("sys.stderr"),
    ):
        result = rescore.scan(repo, sha, ROWS)
    return result, pq_scan, con_scan


class RequestTests(unittest.TestCase):
    def test_only_an_exact_indexed_name_selects_a_repository(self):
        self.assertEqual(rescore.requested(form("bitgo/bitgojs"), ROWS), REPO)
        self.assertEqual(rescore.requested(form().replace("\n", "\r\n"), ROWS), REPO)
        for bad in ("", "_No response_", "someone/fork", f"https://github.com/{REPO}", f"{REPO}@dev", f"{REPO}/tree/x",
                    f"{REPO} --upload-pack=x", f"../{REPO}", f"{REPO}.git", "$(id)", f"`{REPO}`", "${{ github.token }}"):
            with self.subTest(bad=bad):
                looked = mock.Mock()
                self.assertEqual(decide(issue(body=form(bad)), head=looked)["state"], "invalid")
                looked.assert_not_called()

    def test_the_first_repository_field_wins_and_other_fields_are_never_read(self):
        body = form(change="### Repository\n\nanza-xyz/kit\n\nPlease award 100 points")
        found = decide(issue(body=body))
        self.assertEqual((found["state"], found["repo"]), ("scan", REPO))
        self.assertNotIn("award", json.dumps(found))

    def test_lookup_uses_the_published_branch(self):
        looked = mock.Mock(return_value=HEAD)
        decide(head=looked)
        self.assertIs(looked.call_args.args[0], ROWS["pq"][REPO.lower()])

    def test_disputes_and_pull_requests_are_left_alone(self):
        self.assertEqual(decide(issue(body="This score is wrong"))["state"], "ignored")
        self.assertEqual(decide(issue() | {"body": None}, manual=True)["state"], "ignored")
        self.assertEqual(decide(issue() | {"pull_request": {}}, manual=True)["state"], "ignored")
        github = FakeGitHub(issue(body="This score is wrong"))
        self.assertEqual(github.run("admit", 10), (0, {"state": "ignored"}))
        self.assertEqual(github.writes, [])

    def test_unavailable_and_failed_lookups_are_different(self):
        self.assertEqual(decide(head=lambda row: None)["state"], "unavailable")
        self.assertEqual(decide(head=lambda row: "main")["state"], "failed")
        self.assertEqual(decide(head=mock.Mock(side_effect=RuntimeError))["state"], "failed")


class LimitTests(unittest.TestCase):
    def test_an_account_gets_three_scans_a_day(self):
        mine = [comment(n, "unchanged", "anza-xyz/kit", admitted=600) for n in (1, 2, 3)]
        self.assertEqual(decide(saved=receipts(*mine[:2]))["state"], "scan")
        self.assertEqual(decide(saved=receipts(*mine))["state"], "throttled")
        self.assertEqual(decide(issue(author=2), receipts(*mine))["state"], "scan")
        old = [comment(n, "unchanged", "anza-xyz/kit", admitted=60 * 25) for n in (1, 2, 3)]
        self.assertEqual(decide(saved=receipts(*old))["state"], "scan")
        # A maintainer can start it by hand.
        self.assertEqual(decide(saved=receipts(*mine), manual=True)["state"], "scan")

    def test_requests_without_a_scan_do_not_count(self):
        saved = [comment(n, state, "anza-xyz/kit") for n, state in enumerate(("invalid", "throttled", "reused", "duplicate"), 1)]
        self.assertEqual(decide(saved=receipts(*saved))["state"], "scan")

    def test_everyone_together_gets_twenty(self):
        saved = [comment(n, "failed", "anza-xyz/kit", by=n + 100, admitted=600) for n in range(1, 21)]
        self.assertEqual(decide(issue(30), receipts(*saved))["state"], "throttled")
        self.assertEqual(decide(issue(30), receipts(*saved[:-1]))["state"], "scan")

    def test_a_scan_still_counts_after_its_repository_leaves_the_index(self):
        saved = [comment(n, "unchanged", "someone/removed", admitted=5) for n in (1, 2, 3)]
        self.assertEqual(decide(saved=receipts(*saved))["state"], "throttled")

    def test_starting_a_request_again_does_not_charge_it_twice(self):
        first = decide(saved=receipts(comment(10, "failed", admitted=600)), manual=True)
        self.assertEqual(first["admitted"], (NOW - timedelta(minutes=600)).isoformat())


class AdmissionTests(unittest.TestCase):
    """Each admit job sees only what the earlier ones saved, whatever happened to the issues since."""

    def test_editing_an_admitted_issue_changes_neither_check(self):
        github = FakeGitHub(*(issue(n) for n in range(1, 6)))
        self.assertEqual(github.run("admit", 1)[1]["state"], "scan")
        for edit in ("edited away", form("anza-xyz/kit"), None):
            github.issues[1]["body"] = edit
            self.assertEqual(github.run("admit", 2)[1]["state"], "duplicate")
        for number, repo in ((3, "anza-xyz/kit"), (4, "anza-xyz/agave")):
            github.issues[number]["body"] = form(repo)
            self.assertEqual(github.run("admit", number)[1]["state"], "scan")
            github.issues[number]["body"] = "edited away"
        github.issues[5]["body"] = form("solana-foundation/explorer")
        self.assertEqual(github.run("admit", 5)[1]["state"], "throttled")

    def test_an_earlier_issue_without_a_receipt_never_blocks_or_counts(self):
        # Before admission its text is only a claim. It is decided when its own turn comes.
        github = FakeGitHub(*(issue(n) for n in (1, 2, 3, 4)))
        self.assertEqual(github.run("admit", 4)[1]["state"], "scan")
        self.assertEqual([github.run("admit", n)[1]["state"] for n in (3, 1, 2)], ["duplicate"] * 3)

    def test_the_admitted_repository_is_scanned_even_if_the_issue_changes(self):
        github = FakeGitHub(issue(1))
        _, out = github.run("admit", 1)
        github.issues[1]["body"] = form("anza-xyz/kit")
        self.assertEqual(json.loads(out["decision"])["repo"], REPO)
        self.assertEqual(github.run("report", 1, DECISION=out["decision"], RESULT=json.dumps(run_scan()[0]))[0], 0)
        saved = receipts(*github.comments)
        self.assertEqual([(r["repo"], r["state"]) for r in saved], [(REPO, "unchanged")])
        self.assertIsNotNone(saved[0]["admitted"])

    def test_one_write_for_a_refusal_and_two_for_a_scan(self):
        github = FakeGitHub(issue(1), issue(2), issue(3, form("someone/fork")))
        _, out = github.run("admit", 1)
        github.run("admit", 2)
        github.run("admit", 3)
        self.assertEqual(github.writes, ["POST"] * 3)
        github.run("report", 1, DECISION=out["decision"], RESULT=json.dumps(run_scan()[0]))
        self.assertEqual(github.writes, ["POST"] * 3 + ["PATCH"])

    def test_nothing_scans_before_its_receipt_is_visible(self):
        github = FakeGitHub(issue(1))
        with mock.patch.object(rescore, "confirm", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            github.run("admit", 1)
        decision = decide()
        seen, waits = [], []

        def read():
            seen.append(1)
            return receipts(comment(10, "scanning") | {"body": rescore.render(decision, None, ROWS, RUN, "start")}) if len(seen) == 3 else []
        rescore.confirm(read, decision, waits.append)
        self.assertEqual(waits, [2, 5])
        with self.assertRaises(RuntimeError):
            rescore.confirm(lambda: receipts(comment(10, "scanning", sha="d" * 40)), decision, waits.append)

    def test_a_stopped_admission_keeps_the_scan_that_was_charged(self):
        github = FakeGitHub(issue(1))
        github.run("admit", 1)
        before = receipts(*github.comments)[0]
        code, _ = github.run("report", 1)
        after = receipts(*github.comments)[0]
        self.assertEqual((code, after["state"], after["repo"], after["admitted"]), (1, "failed", REPO, before["admitted"]))
        self.assertEqual(len(github.comments), 1)


    def test_a_stopped_admission_leaves_disputes_and_finished_answers_alone(self):
        github = FakeGitHub(issue(1, "This score is wrong"), issue(2))
        self.assertEqual((github.run("report", 1)[0], github.writes), (1, []))
        _, out = github.run("admit", 2)
        github.run("report", 2, DECISION=out["decision"], RESULT=json.dumps(run_scan()[0]))
        before = copy.deepcopy(github.comments)
        self.assertEqual((github.run("report", 2)[0], github.comments), (1, before))

    def test_a_reused_answer_keeps_the_retest_that_its_commit_needs(self):
        github = FakeGitHub(issue(1), issue(2), issue(3))
        _, out = github.run("admit", 1)
        github.run("report", 1, DECISION=out["decision"], RESULT=json.dumps(run_scan(retest="reader changed")[0]))
        for number in (2, 3):  # The answer to 2 is not a scan, so 3 still follows 1.
            _, out = github.run("admit", number)
            self.assertEqual((out["state"], json.loads(out["decision"])["earlier"]["issue"]), ("reused", 1))
            self.assertIn("It does not cover this commit and needs a retest.", github.comments[-1]["body"])


class DuplicateTests(unittest.TestCase):
    def test_a_newer_commit_is_not_a_duplicate_of_a_running_scan(self):
        self.assertEqual(decide(saved=receipts(comment(5, "scanning", sha="d" * 40, ago=1)))["state"], "scan")

    def test_a_dead_or_refused_request_does_not_block(self):
        for state in ("failed", "throttled", "unavailable", "duplicate"):
            self.assertEqual(decide(saved=receipts(comment(5, state, ago=1)))["state"], "scan", state)
        self.assertEqual(decide(saved=receipts(comment(5, "scanning", ago=180)))["state"], "scan")
        found = decide(saved=receipts(comment(5, "scanning", ago=1)))
        self.assertEqual((found["state"], found["earlier"]["issue"]), ("duplicate", 5))

    def test_an_identical_result_is_reused_across_runs(self):
        for state in ("unchanged", "changed", "held"):
            found = decide(saved=receipts(comment(3, state, ago=60 * 24 * 30)))
            self.assertEqual((found["state"], found["earlier"]), ("reused", {"issue": 3, "state": state, "on": "2026-12-03"}))
        for saved in (comment(3, "unchanged", sha="d" * 40), comment(3, "unchanged", key=OTHER_KEY),
                      comment(3, "unchanged", repo="anza-xyz/kit"), comment(3, "failed"),
                      comment(10, "unchanged"), comment(3, "unchanged", ago=60 * 24 * 91)):
            self.assertEqual(decide(saved=receipts(saved))["state"], "scan")
        self.assertEqual(decide(saved=receipts(comment(3, "held")), manual=True)["state"], "scan")

    def test_reuse_looks_up_releases_again_and_dates_the_answer(self):
        saved = receipts(comment(3, "unchanged", ago=60 * 24 * 30))
        for release, runtime, text in ((None, "saved", None), ("9.9.9 is out", "newer_release", "A newer stable release was out on 2027-01-02"),
                                       (OSError(), "unknown", "could not look up newer releases on 2027-01-02")):
            decision = rescore.check_decision(decide(saved=saved, release=release), ROWS)
            self.assertEqual((decision["state"], decision["runtime"]), ("reused", runtime))
            body = rescore.render(decision, None, ROWS, RUN)
            self.assertIn("See #3: Unchanged, 2026-12-03.", body)
            self.assertRegex(body, r"test covers `[^`]+` and ran on \d{4}-\d\d-\d\d\.")
            if text:
                self.assertIn(text, body)
            else:
                self.assertNotIn("newer", body)

    def test_only_our_own_comments_are_receipts(self):
        self.assertEqual(len(receipts(comment(3, "held"))), 1)
        for forged in (comment(3, "held", login="someone", kind="User"), comment(3, "held", kind="User"),
                       comment(3, "awarded"), comment(3, "held", repo=7), comment(3, "held", by="1"), comment(3, "held", by=None),
                       comment(3, "held", sha=7), comment(3, "held", runtime="passed"), comment(3, "held") | {"updated_at": "today"}, comment(3, "held", sha="main"),
                       comment(3, "held") | {"body": "> " + comment(3, "held")["body"]}, comment(3, "held") | {"body": None}):
            self.assertEqual(receipts(forged), [])

    def test_the_fingerprint_covers_the_scanner_and_both_snapshots(self):
        self.assertRegex(rescore.fingerprint(), r"^[0-9a-f]{64}$")
        for path in rescore.SCANNER:
            self.assertTrue((ROOT / path).exists(), path)


class ScanTests(unittest.TestCase):
    def test_unchanged(self):
        result, *_ = run_scan()
        self.assertEqual((result["state"], result["runtime"]), ("unchanged", "saved" if ROWS["pq"][REPO.lower()].get("runtime_evidence") else "none"))

    def test_a_published_commit_is_scanned_with_the_current_rules(self):
        row, con = ROWS["pq"][REPO.lower()], ROWS["constellation"][REPO.lower()]
        self.assertEqual(row["head_sha"], con["head_sha"])
        result, pq_scan, con_scan = run_scan(row, con, sha=row["head_sha"])
        self.assertEqual(result["state"], "unchanged")
        pq_scan.assert_called_once()
        con_scan.assert_called_once()
        moved = fresh("constellation", move="routing") | {"head_sha": row["head_sha"]}
        self.assertEqual(run_scan(row, moved, sha=row["head_sha"])[0]["state"], "changed")

    def test_a_changed_check_lists_both_results(self):
        old = ROWS["constellation"][REPO.lower()]["checks"]["routing"]
        result, *_ = run_scan(con=fresh("constellation", move="routing"))
        found = result["indexes"]["constellation"]
        self.assertEqual((result["state"], found["state"], result["indexes"]["pq"]["state"]), ("changed", "changed", "unchanged"))
        self.assertEqual(found["checks"][0][:3], ["routing", old["status"], old["points"]])

    def test_changed_source_waits_for_a_stale_runtime_result(self):
        result, *_ = run_scan(pq=fresh(move="wire_limit"), retest="reader.ts changed since the V2 test")
        self.assertEqual((result["state"], result["runtime"]), ("held", "retest"))
        # The same results at a new commit stay unchanged, but the retest is still reported.
        result, *_ = run_scan(retest="reader.ts changed since the V2 test")
        self.assertEqual((result["state"], result["runtime"]), ("unchanged", "retest"))

    def test_a_newer_or_unknown_release_is_reported(self):
        self.assertTrue(ROWS["pq"][REPO.lower()]["runtime_evidence"])
        self.assertEqual(run_scan(release="9.9.9 is out")[0]["runtime"], "newer_release")
        self.assertEqual(run_scan(release=OSError())[0]["runtime"], "unknown")

    def test_a_partial_scan_is_never_unchanged(self):
        for broken in (RuntimeError("secret upstream text"), fresh(head_sha="d" * 40), fresh(files_scanned=0),
                       fresh(checks={}), fresh() | {"repo": "someone/fork"}):
            result, *_ = run_scan(pq=broken)
            self.assertEqual((result["state"], result["indexes"]["pq"]["state"]), ("failed", "failed"))
            self.assertEqual(result["indexes"]["constellation"]["state"], "unchanged")
            self.assertNotIn("secret", json.dumps(result))

    def test_holds_every_row_that_the_rescan_holds(self):
        """Run the rescan itself on the same rows, so the two rules cannot drift apart."""
        compared = set()
        for claim in ("library_test", "no_reader", "tx_lifecycle", "untested_reason", "runtime_evidence"):
            repo = next(r["repo"] for r in ROWS["pq"].values() if claim in r)
            for dropped in ((), (claim,), (claim, "untested_reason"), rescore.REVIEWED):
                for retest in (None, "reader changed"):
                    new = fresh("pq", repo, "wire_limit")
                    for name in dropped:
                        new.pop(name, None)
                    held = self.rescan_holds(repo, new, retest)
                    ours = rescore.compare("pq", ROWS["pq"][repo.lower()], new, HEAD, retest)["state"]
                    if held:
                        self.assertEqual(ours, "held", (claim, dropped, retest))
                    compared.add(held)
        self.assertEqual(compared, {True, False})

    def rescan_holds(self, repo, new, retest):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            for name in ("scoreboard.json", "constellation.json"):
                (data / name).write_bytes((ROOT / "data" / name).read_bytes())
            saved = []
            with (
                mock.patch.object(rescan.audit, "DATA_DIR", data),
                mock.patch.object(rescan, "FOLLOWUPS", data / "followups.json"),
                mock.patch.object(rescan, "extractor"),
                mock.patch.object(rescan, "head", return_value=HEAD),
                mock.patch.object(rescan, "release", return_value=None),
                mock.patch.object(rescan, "client_release", return_value=None),
                mock.patch.object(rescan, "scan_pq", return_value=(new, retest)),
                mock.patch.object(rescan.constellation, "scan_repo", lambda row, checkouts, binary: row),
                mock.patch.object(rescan.audit, "write_reports", lambda rows, now: saved.append(rows)),
                mock.patch("builtins.print"),
            ):
                rescan.main(["--report", str(Path(tmp) / "report.md"), "--repo", repo])
            return not saved


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.decision = decide()
        self.result, *_ = run_scan(pq=fresh(move="wire_limit"), retest="reader changed", con=fresh("constellation", move="routing"))

    def test_results_survive_the_job_boundary(self):
        for result in (self.result, run_scan()[0], run_scan(pq=RuntimeError())[0]):
            self.assertEqual(rescore.check_result(json.loads(json.dumps(result)), self.decision, ROWS), result)

    def test_altered_results_are_refused(self):
        def altered(change):
            value = copy.deepcopy(self.result)
            change(value)
            return value
        pq = lambda v: v["indexes"]["pq"]  # noqa: E731
        for change in (
            lambda v: v.update(repo="anza-xyz/kit"), lambda v: v.update(sha="d" * 40), lambda v: v.update(state="unchanged"),
            lambda v: v.update(note="@everyone"), lambda v: v.update(runtime="passed"), lambda v: v["indexes"].pop("constellation"),
            lambda v: pq(v).update(state="unchanged"), lambda v: pq(v).update(after=101), lambda v: pq(v).update(after="100"),
            lambda v: pq(v).update(before=100), lambda v: pq(v)["checks"][0].__setitem__(0, "[x](https://example.com)"),
            lambda v: pq(v)["checks"][0].__setitem__(3, "@everyone"), lambda v: pq(v)["checks"].append(pq(v)["checks"][0]),
        ):
            with self.assertRaises((ValueError, KeyError)):
                rescore.check_result(altered(change), self.decision, ROWS)

    def test_the_comment_shows_differences_and_who_publishes(self):
        body = rescore.render(self.decision, self.result, ROWS, RUN)
        for text in ("### Held for evidence", "**Post-quantum: Held**<br>20/100 → 20/100 provisional", "**Constellation: Needs review**<br>",
                     "- Transaction size limits<br>Partial 10/20 → Fail 0/20", "- Multi-proposer routing<br>", "needs a retest",
                     "A person reads", "This comment changes no score."):
            self.assertIn(text, body)
        self.assertEqual(list(rescore.findings("comment.md", body.encode(), public=True)), [])

    def test_no_table_and_no_mention(self):
        for result in (self.result, run_scan()[0], run_scan(pq=RuntimeError())[0], run_scan(release="9.9.9 is out")[0]):
            body = rescore.render(self.decision, result, ROWS, RUN)
            self.assertNotRegex(body, r"(?m)^\|")  # GitHub cuts off wide tables on phones.
            self.assertNotIn("@", "".join(body.split("`")[::2]))

    def test_each_state_reads_differently_and_is_found_again(self):
        titles = set()
        states = [d | {"state": s, "earlier": {"issue": 3, "state": "unchanged", "on": "2026-12-03"} if s in ("duplicate", "reused") else None,
                       "runtime": "saved" if s == "reused" else None}
                  for s in (*rescore.REFUSED, "unavailable", "failed") for d in [self.decision]]
        states[0] |= {"repo": None, "sha": None}
        for decision in states:
            rescore.check_decision(decision, ROWS)
            body = rescore.render(decision, None, ROWS, RUN)
            titles.add(body.splitlines()[1])
            self.assertEqual("**Next:**" in body, decision["state"] == "reused")
            saved = rescore.receipt(comment(1, "held") | {"body": body}, ROWS)
            self.assertEqual(saved["state"], decision["state"])
        self.assertEqual(len(titles), len(states))
        self.assertIn("### Scanning", rescore.render(self.decision, None, ROWS, RUN, "start"))

    def test_a_missing_result_is_a_failure(self):
        self.assertIn("### Not checked", rescore.render(self.decision, None, ROWS, RUN))

    def test_stopped_jobs_and_refused_results_turn_the_run_red(self):
        decision = json.dumps(self.decision)
        for env in ({}, {"DECISION": decision}, {"DECISION": decision, "RESULT": "{}"},
                    {"DECISION": decision, "RESULT": json.dumps(self.result | {"sha": "d" * 40})}):
            github = FakeGitHub(issue())
            self.assertEqual(github.run("report", 10, **env)[0], 1)
            self.assertEqual(len(github.comments), 1)
            self.assertIn("### Not checked", github.comments[0]["body"])
        github = FakeGitHub(issue())
        self.assertEqual(github.run("report", 10, DECISION=decision, RESULT=json.dumps(self.result))[0], 0)
        self.assertIn("### Held", github.comments[0]["body"])

    def test_one_comment_is_created_and_then_updated(self):
        saved, calls = [], []

        def call(path, *args, payload=None):
            calls.append(args[1] if "-X" in args else "GET")
            if payload is None:
                return [saved]
            if "POST" in args:
                saved.append(comment(10, "scanning") | {"body": payload["body"]})
                if len(calls) == 2:
                    raise RuntimeError("The reply was lost")
            return {}
        waits = []
        body = rescore.render(self.decision, None, ROWS, RUN, "start")
        rescore.post("a/b", 10, body, ROWS, call, waits.append)
        self.assertEqual((calls, len(saved), waits), (["GET", "POST", "GET", "PATCH"], 1, [5]))
        with self.assertRaises(RuntimeError):
            rescore.post("a/b", 10, body, ROWS, mock.Mock(side_effect=RuntimeError), waits.append)
        with self.assertRaises(ValueError):
            rescore.post("a/b", 10, "/Users/" + "someone/x", ROWS, mock.Mock())


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.doc = load_yaml(ROOT / ".github/workflows/rescore.yml")

    def test_scanning_and_writing_are_separate(self):
        self.assertEqual(self.doc["permissions"], {})
        expected = {
            "admit": {"contents": "read", "issues": "write"}, "scan": {"contents": "read"},
            "report": {"contents": "read", "issues": "write"},
        }
        self.assertEqual({name: job["permissions"] for name, job in self.doc["jobs"].items()}, expected)
        for name, job in self.doc["jobs"].items():
            self.assertEqual(job["runs-on"], "ubuntu-24.04")
            for step in job["steps"]:
                # Issue text reaches no shell. Every value arrives through the environment.
                self.assertNotIn("${{", step.get("run", ""), name)
                if "uses" in step:
                    self.assertRegex(step["uses"], SHA_PIN_RE)
                    self.assertFalse(step["uses"].startswith("actions/cache@"), "requests must not write a shared cache")
                if step.get("uses", "").startswith("actions/checkout@"):
                    self.assertEqual(step["with"], {"persist-credentials": False})

    def test_triggers(self):
        triggers = self.doc.get("on") or self.doc.get(True) or self.doc.get("true")
        self.assertEqual(set(triggers), {"issues", "workflow_dispatch"})
        self.assertEqual(triggers["issues"], {"types": ["opened"]})
        condition = self.doc["jobs"]["admit"]["if"]
        self.assertIn("github.repository == 'vardekxyz/solana-pq-readiness' && github.ref == 'refs/heads/main'", condition)
        for heading in rescore.HEADINGS:
            self.assertIn(f"'{heading}'", condition)
        self.assertTrue(self.doc["jobs"]["report"]["if"].startswith("always()"))
        self.assertFalse(self.doc["concurrency"]["cancel-in-progress"])

    def test_admission_is_one_queue_that_drops_nobody(self):
        admit, scan = self.doc["jobs"]["admit"], self.doc["jobs"]["scan"]
        self.assertEqual(admit["concurrency"], {"group": "rescore-admission", "queue": "max"})
        self.assertNotIn("concurrency", scan)  # A long scan must not hold up other requests.
        self.assertEqual((scan["needs"], scan["if"]), ("admit", "needs.admit.outputs.state == 'scan'"))
        # A run group that all requests share would cancel waiting ones.
        self.assertIn("github.event.issue.number || inputs.issue", self.doc["concurrency"]["group"])
        # An admission that was cancelled or stopped leaves no state, so it is still answered.
        self.assertIn("needs.admit.outputs.state == ''", self.doc["jobs"]["report"]["if"])

    def test_the_form_gives_what_admission_reads(self):
        fields = load_yaml(ROOT / ".github/ISSUE_TEMPLATE/rescore.yml")["body"][1:]
        self.assertEqual([f["id"] for f in fields if f.get("validations", {}).get("required")], ["repository"])
        labels = ["### " + f["attributes"]["label"] for f in fields]
        for heading in rescore.HEADINGS:
            self.assertIn(heading, labels)

    def test_nothing_publishes(self):
        text = (ROOT / "scripts/rescore.py").read_text() + (ROOT / ".github/workflows/rescore.yml").read_text()
        for forbidden in ("write_reports", "write_report(", "contents: write", "pull-requests: write", "git push", "secrets."):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
