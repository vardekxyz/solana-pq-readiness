import copy
import io
import json
import re
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import audit
import constellation
import solpq
from scripts import scan_coverage
from scripts.sync_baseline import compact
from verification.runtime import score_fields

ROOT = Path(__file__).resolve().parents[1]
OLD, NEW = "a" * 40, "b" * 40
SAME, HELD, GONE = "anza-xyz/kit", "okx/js-wallet-sdk", "MeteoraAg/damm-v2"
SINCE, SNAPSHOT, UNTIL = "2026-12-31T08:06:00Z", "2026-12-31T08:17:38Z", "2026-12-31T08:19:00Z"
PUBLISHED = "2026-12-30T21:06:28Z"


class ScanCoverageTest(unittest.TestCase):
    """Three published rows with receipts: one unchanged, one held and one that GitHub does not serve."""

    def setUp(self):
        self.data = {}
        for index, name in scan_coverage.SNAPSHOTS.items():
            saved = json.loads((ROOT / f"data/{name}.json").read_text())["repos"]
            self.data[index] = [copy.deepcopy(next(r for r in saved if r["repo"] == repo)) for repo in (SAME, HELD, GONE)]
        for rows in self.data.values():
            rows[2].pop("source_note", None)
        self.receipts = [{"repo": repo, **{i: copy.deepcopy(self.data[i][n]) for i in self.data}} for n, repo in enumerate((SAME, HELD))]
        self.receipts.append({"repo": GONE, "pq_error": "gh: Not Found (HTTP 404)", "constellation_error": "Repository not found. not found"})
        for receipt in self.receipts:
            # Some receipts finish after the snapshot time, as seven did on Dec 31, 2026.
            receipt["scanned_at"] = "2026-12-31T08:18:27+00:00"
        moved = self.receipts[1]
        moved["pq"]["head_sha"] = moved["constellation"]["head_sha"] = NEW
        moved["pq"]["checks"]["wire_limit"].update(status="FAIL", points=0)
        moved["pq"].update(score_fields(HELD, moved["pq"]["checks"], NEW))
        self.revisions = [
            {"repo": r["repo"], "recorded_sha": r["head_sha"], "listed_branch": r["default_branch"], "lookup": lookup, "observed_sha": sha,
             "observed_at": "2026-12-31T08:17:30.1+00:00"}
            for r, lookup, sha in zip(self.data["pq"], ("observed", "observed", "unavailable"), (self.data["pq"][0]["head_sha"], NEW, None))
        ]
        self.receipts[0]["constellation"]["head_sha"] = self.data["pq"][0]["head_sha"]
        self.data["constellation"][0]["head_sha"] = self.data["pq"][0]["head_sha"]

    def found(self, index="pq"):
        window = scan_coverage.scan_window(SINCE, UNTIL, SNAPSHOT, PUBLISHED)
        receipts, revisions = scan_coverage.validate(self.data, self.receipts, self.revisions, window)
        return scan_coverage.coverage(index, self.data[index], receipts, revisions)

    def test_each_row_is_counted_once_by_what_was_read(self):
        found = self.found()
        self.assertEqual((found["indexed"], found["scanned"], found["current"]), (3, 2, 1))
        self.assertEqual((found["fresh_scores_matching"], found["fresh_scores_unpublished"]), (1, 1))
        self.assertEqual([r["repo"] for r in found["unavailable"]], [GONE])
        [held] = found["retained"]
        self.assertEqual((held["held"], held["observed_sha"]), (["wire_limit: PASS to FAIL"], NEW))
        self.assertEqual(held["score_difference"], "checks")
        self.assertEqual(self.found("constellation")["retained"][0]["held"], [])

    def test_wrong_receipts_are_refused_before_counting(self):
        receipts, revisions = self.receipts, self.revisions
        cases = {
            "duplicate receipt": (lambda: receipts.append({**receipts[0], "repo": SAME.upper()}), "scan receipts: duplicate"),
            "unexpected receipt": (lambda: receipts.append({**receipts[0], "repo": "x/y"}), "scan receipts: unexpected"),
            "receipt without a name": (lambda: receipts[0].pop("repo"), "scan receipts: unexpected"),
            "missing receipt": (lambda: receipts.pop(0), "scan receipts: missing"),
            "missing 404 receipt": (lambda: receipts.pop(2), "scan receipts: missing"),
            "duplicate revision": (lambda: revisions.append(revisions[0]), "revision receipts: duplicate"),
            "unexpected revision": (lambda: revisions.append({**revisions[0], "repo": "x/y"}), "revision receipts: unexpected"),
            "missing revision": (lambda: revisions.pop(), "revision receipts: missing"),
            "revision of another row": (lambda: revisions[0].update(recorded_sha="c" * 40), "describes another row"),
            "failed lookup": (lambda: revisions[0].update(lookup="failed"), "lookup failed"),
            "row of another repository": (lambda: receipts[0].update(pq=receipts[1]["pq"]), "another repository or index"),
            "swapped indexes": (lambda: receipts[0].update(pq=receipts[0]["constellation"]), "another repository or index"),
            "one index missing": (lambda: receipts[0].pop("constellation"), "no constellation scan"),
            "stale commit": (lambda: receipts[1]["constellation"].update(head_sha="c" * 40), "not of the observed commit"),
            "edited score": (lambda: receipts[1]["pq"].update(score=100), "does not follow"),
            "scan of an unavailable repository": (lambda: receipts[2].update(pq=receipts[0]["pq"]), "scanned but unavailable"),
            "unavailable without a 404": (lambda: receipts[2].update(pq_error="HTTP 502"), "no confirmed 404"),
            "scan of the day before": (lambda: receipts[0].update(scanned_at="2026-12-30T08:18:27+00:00"), "the scan is outside"),
            "404 of the day before": (lambda: receipts[2].update(scanned_at="2026-12-30T08:18:27+00:00"), "the scan is outside"),
            "scan after the window": (lambda: receipts[0].update(scanned_at="2026-12-31T08:19:01+00:00"), "the scan is outside"),
            "lookup of the day before": (lambda: revisions[1].update(observed_at="2026-12-30T08:17:30+00:00"), "the branch lookup is outside"),
            "scan without a time": (lambda: receipts[0].pop("scanned_at"), "no time with a zone"),
            "scan without a zone": (lambda: receipts[0].update(scanned_at="2026-12-31T08:18:27"), "no time with a zone"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.setUp()
                receipts, revisions = self.receipts, self.revisions
                change()
                with self.assertRaisesRegex(ValueError, message):
                    self.found()

    def test_the_window_belongs_to_the_snapshot_and_ignores_the_current_time(self):
        window = scan_coverage.scan_window(SINCE, UNTIL, SNAPSHOT, PUBLISHED)
        self.assertEqual(window, (datetime(2026, 12, 31, 8, 6, tzinfo=timezone.utc), datetime(2026, 12, 31, 8, 19, tzinfo=timezone.utc)))
        # Recording the same published snapshot again needs no newer window.
        self.assertEqual(scan_coverage.scan_window(SINCE, UNTIL, SNAPSHOT, SNAPSHOT), window)
        cases = {
            "window of an earlier scan": (("2026-12-30T08:00:00Z", "2026-12-30T09:00:00Z", SNAPSHOT, PUBLISHED), "does not cover"),
            "window after the snapshot": (("2026-12-31T08:18:00Z", UNTIL, SNAPSHOT, PUBLISHED), "does not cover"),
            "reversed window": ((UNTIL, SINCE, SNAPSHOT, PUBLISHED), "does not cover"),
            "window stretched over the published snapshot": (("2026-12-30T08:00:00Z", UNTIL, SNAPSHOT, PUBLISHED), "starts before"),
            "window without a zone": (("2026-12-31T08:06:00", UNTIL, SNAPSHOT, PUBLISHED), "no time with a zone"),
        }
        for name, (values, message) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(ValueError, message):
                scan_coverage.scan_window(*values)

    def test_file_name_must_match_its_repository(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "a__b.json").write_text('{"repo": "a/c"}')
            with self.assertRaisesRegex(ValueError, "names a/c"):
                scan_coverage.read_receipts(Path(folder))

    def test_same_commit_with_another_result_and_unexplained_scores_are_refused(self):
        self.data["pq"][0]["score"] -= 1
        with self.assertRaisesRegex(ValueError, "same commit"):
            self.found()
        row = {"repo": "a/b", "score": 1}
        with self.assertRaisesRegex(ValueError, "unexplained"):
            scan_coverage.difference(row, {**row, "score": 2}, [])
        self.assertEqual(scan_coverage.difference(row, {**row, "score": 2, "no_reader": {}}, []), "notes")
        self.assertEqual(scan_coverage.difference(row, {**row, "score": 2, "no_reader": {}}, ["x"]), "checks and notes")

    def test_failure_at_any_rename_restores_every_published_file(self):
        real = Path.replace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            names = ("scoreboard.json", "constellation.json", "AUDIT_SUMMARY.md")
            for name in names[:2]:
                (root / name).write_bytes((ROOT / "data" / name).read_bytes())
            inputs = {f"{name}.json" for name in ("sync-base", "pulse-history", *scan_coverage.PULSE_INPUTS)}
            for name in inputs:
                (root / name).write_text("{}")
            (root / names[2]).write_text("previous summary\n")
            rows = {i: json.loads((root / f"{n}.json").read_text())["repos"] for i, n in scan_coverage.SNAPSHOTS.items()}
            before = {name: (root / name).read_bytes() for name in names}
            # The saved rows keep their notes only while their repositories are unavailable.
            gone = sorted({r["repo"] for saved in rows.values() for r in saved if r.get("source_note")})
            found = {"heads_checked_at": "2026-12-31T08:17:30Z", "indexed": 266, "scanned": 0, "current": 0, "fresh_scores_matching": 0,
                     "fresh_scores_unpublished": 0, "unavailable": [{"repo": repo} for repo in gone], "retained": []}
            at = json.loads((root / names[0]).read_text())["generated_at"]
            with (
                patch.multiple(audit, DATA_DIR=root, BASE_DIR=root),
                patch.object(scan_coverage, "published_state", return_value={"scoreboard": {"generated_at": at}}), patch.object(scan_coverage, "require_pulse"),
                patch.object(scan_coverage, "validate", return_value=({}, {})),
                patch.object(scan_coverage, "coverage", side_effect=lambda *a: dict(found)),
                patch.object(scan_coverage, "verify_snapshot"), patch.object(scan_coverage, "average"), patch.object(audit, "verify_snapshot"),
                redirect_stdout(io.StringIO()),
            ):
                for fail_at in range(3):
                    published = []

                    def replace(path, target, fail_at=fail_at, published=published):
                        # Count only renames onto published files, not writes inside the stage.
                        if Path(target).parent == root and path.suffix != ".old":
                            if len(published) == fail_at:
                                raise OSError("disk full")
                            published.append(target)
                        return real(path, target)

                    with self.subTest(fail_at), patch.object(Path, "replace", replace), self.assertRaisesRegex(OSError, "disk full"):
                        scan_coverage.publish([], [], [], at, at)
                    self.assertEqual(len(published), fail_at)
                    self.assertEqual({name: (root / name).read_bytes() for name in names}, before)
                    self.assertEqual({p.name for p in root.iterdir()}, {*names, *inputs})
                scan_coverage.publish([], [], [], at, at)
            after = json.loads((root / names[1]).read_text())
            self.assertEqual(after["scan_coverage"], found)
            self.assertEqual(after["repos"], rows["constellation"])
            self.assertIn("Freshly Scanned", (root / names[2]).read_text())

    def test_only_unavailable_rows_get_a_note_and_an_earlier_note_stays(self):
        found, rows = self.found(), self.data["pq"]
        scan_coverage.label_availability(rows, found)
        self.assertEqual([r["repo"] for r in rows if "source_note" in r], [GONE])
        self.assertIn(f"last verified commit, {rows[2]['short_sha']}", rows[2]["source_note"])
        rows[2]["source_note"] = "earlier"
        scan_coverage.label_availability(rows, found)
        self.assertEqual(rows[2]["source_note"], "earlier")

    def test_a_recovered_repository_loses_only_the_scanner_note(self):
        scanner = scan_coverage.NOTE.format(OLD[:8])
        for index, rows in self.data.items():
            found = self.found(index)
            # One current and one retained row. Both were read, so neither may still claim a 404.
            for row, status in zip(rows[:2], ("current", "retained")):
                with self.subTest(index=index, status=status):
                    self.assertEqual(row["repo"] in [r["repo"] for r in found["retained"]], status == "retained")
                    before = copy.deepcopy(row)
                    row["source_note"] = scanner
                    scan_coverage.label_availability(rows, found)
                    self.assertEqual(row, before)
                    for manual in ("The maintainers moved this repository.", scanner + " Confirmed with the maintainers."):
                        row["source_note"] = manual
                        scan_coverage.label_availability(rows, found)
                        self.assertEqual(row.pop("source_note"), manual)

    def test_a_recovered_archive_without_scanner_inputs_needs_a_reviewed_row(self):
        scanner = scan_coverage.NOTE.format(OLD[:8])
        for index, rows in self.data.items():
            found, row = self.found(index), rows[0]
            del row["scanner_inputs"]
            for note in (scanner, scanner + " Confirmed with the maintainers.", "GitHub returned 404 in an earlier scan.", None):
                with self.subTest(index=index, note=note):
                    row["source_note"] = note
                    before = copy.deepcopy(row)
                    with self.assertRaisesRegex(ValueError, "available again.*Review and publish"):
                        scan_coverage.label_availability(rows, found)
                    self.assertEqual(row, before)

    def test_both_scanners_write_the_note_that_recovery_clears(self):
        for name in ("audit.py", "constellation.py"):
            with self.subTest(name):
                self.assertIn(scan_coverage.NOTE.split("{}")[0], (ROOT / name).read_text())

    def test_summary_names_the_reason_for_each_unpublished_score(self):
        found = self.found()
        found["runtime"] = {"earliest_tested_at": "2026-12-29T22:19+00:00", "latest_tested_at": "2026-12-30T21:05+00:00", "retest_due": [HELD]}
        text = "\n".join(audit.coverage_lines(found))
        for expected in ("2 of 3", f"1 of those 1, because a check result differs at the newer tip (`{HELD}`)", "0 only because reviewed notes",
                         f"1 only because a check result changed (`{HELD}` wire_limit: PASS to FAIL)", "2026-12-29 to 2026-12-30"):
            self.assertIn(expected, text)
        self.assertEqual(audit.coverage_lines(None), [])

    def test_cli_report_states_the_scan_status(self):
        found = {**self.found(), "runtime": {"retest_due": [HELD]}}
        status = [solpq.scan_status({"scan_coverage": found}, row) for row in self.data["pq"]]
        self.assertEqual([s["status"] for s in status], ["current", "held", "unavailable"])
        self.assertEqual([s["observed_sha"] for s in status], [self.data["pq"][0]["head_sha"], NEW, None])
        self.assertEqual([s["reader_retest_due"] for s in status], [False, True, False])
        self.assertIsNone(solpq.scan_status({}, self.data["pq"][0]))

    def test_selective_refresh_reports_unknown_freshness(self):
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            root = Path(folder)
            rows, con = self.data["pq"], self.data["constellation"]
            (root / "scoreboard.json").write_text(json.dumps({"scan_coverage": self.found(), "repos": rows}))
            (root / "constellation.json").write_text(json.dumps({"scan_coverage": self.found("constellation"), "repos": con}))
            now = datetime(2027, 1, 1, tzinfo=timezone.utc)
            with patch.multiple(audit, DATA_DIR=root, BASE_DIR=root), patch.object(audit, "verify_snapshot"), patch.object(constellation, "verify_snapshot"):
                # The writers that rescan.py calls after a selective refresh.
                audit.write_reports(rows, now)
                constellation.write_report(con, root / "constellation.json", now)
                for index in ("pq", "constellation"):
                    with self.subTest(index):
                        report = solpq.report(Namespace(index=index, repo=[HELD], batch=False))
                        self.assertIn("scan", report)
                        self.assertIsNone(report["scan"])
                        with redirect_stdout(io.StringIO()) as text:
                            solpq.render(report)
                        self.assertIn("Scan freshness unknown", text.getvalue())
            self.assertNotIn("Freshly Scanned", (root / "AUDIT_SUMMARY.md").read_text())


class PulsePreconditionTest(unittest.TestCase):
    """A small published state with one entry that only the archive keeps after the snapshot moves."""

    def setUp(self):
        row = {"repo": "bmresearch/Solnet", "head_sha": OLD, "short_sha": OLD[:8], "runtime_status": "FAILED"}
        before = {**row, "head_sha": NEW, "runtime_evidence": None, "library_test": None}
        self.published = {
            "commit": "c" * 40,
            "scoreboard": {"generated_at": "2026-12-30T21:06:28Z", "repos": [row]},
            "sync-base": {"base_commit": "d" * 40, "base_at": "2026-12-30T05:21:47Z", "repositories": [before]},
            "pulse-history": {"events": [{"id": "https://solpq.xyz/pulse/#update-" + "0" * 20, "at": "2026-12-25T00:00:00Z", "title": "older"}]},
            **{name: [name] for name in scan_coverage.PULSE_INPUTS},
        }
        self.current = copy.deepcopy(self.published)
        self.current["scoreboard"]["generated_at"] = "2026-12-31T08:17:38Z"
        self.current["sync-base"] = {"base_commit": "c" * 40, "base_at": "2026-12-30T21:06:28Z", "repositories": [compact(row)]}
        self.entry = {"id": "https://solpq.xyz/pulse/#update-f104b8f68a8ee9a28ffd", "at": "2026-12-30T21:06:28Z", "title": "bmresearch/Solnet · commit observed"}
        self.current["pulse-history"]["events"].append(self.entry)

    def test_archived_entries_and_the_published_baseline_are_required(self):
        # The ID is the one that lib/pulse.ts published for this Solnet change.
        self.assertEqual(scan_coverage.readiness_entries(self.published["sync-base"], self.published["scoreboard"]), {("f104b8f68a8ee9a28ffd", "2026-12-30T21:06:28Z")})
        scan_coverage.require_pulse(self.published, self.current)
        events = lambda: self.current["pulse-history"]["events"]  # noqa: E731
        cases = {
            "archive not run": (lambda: events().pop(), "lacks 1 published"),
            "entry re-dated": (lambda: self.entry.update(at="2026-12-31T08:17:38Z"), "lacks 1 published"),
            "older entry lost": (lambda: events().pop(0), "lost or changed"),
            "older entry edited": (lambda: events()[0].update(title="new"), "lost or changed"),
            "duplicate entry": (lambda: events().append(self.entry), "lost or changed"),
            "old baseline": (lambda: self.current.update({"sync-base": self.published["sync-base"]}), "not the published snapshot"),
            "edited baseline": (lambda: self.current["sync-base"]["repositories"][0].update(head_sha=NEW), "not the published snapshot"),
            "snapshot moved back": (lambda: self.current["scoreboard"].update(generated_at="2026-12-29T00:00:00Z"), "older than"),
            "another input refreshed first": (lambda: self.current.update({"protocol-map": []}), "protocol-map.json changed"),
        }
        for name, (change, message) in cases.items():
            with self.subTest(name):
                self.setUp()
                change()
                with self.assertRaisesRegex(ValueError, message):
                    scan_coverage.require_pulse(self.published, self.current)

    def test_an_unmoved_snapshot_keeps_its_rows_and_baseline(self):
        scan_coverage.require_pulse(self.published, copy.deepcopy(self.published))
        self.current["scoreboard"]["generated_at"] = self.published["scoreboard"]["generated_at"]
        with self.assertRaisesRegex(ValueError, "under the published snapshot date"):
            scan_coverage.require_pulse(self.published, self.current)

    def test_every_archive_input_is_checked(self):
        source = (ROOT / "scripts/archive-pulse.ts").read_text()
        inputs = re.findall(r'"([\w-]+)"', re.search(r"const inputs = \[(.*?)\];", source, re.S)[1])
        self.assertEqual(set(inputs), {"scoreboard", "sync-base", *scan_coverage.PULSE_INPUTS})
