"""Record what a full scan read next to the rows that it published.

Rows keep the commit that a person reviewed, so a snapshot date alone cannot say which
repositories were read, unavailable, or scanned at a newer commit. This reads saved scan
receipts. It never contacts GitHub, changes a check result or changes a score.

Each receipt is RECEIPT_DIRECTORY/owner__name.json with the rows from scan_pq and scan_repo
under "pq" and "constellation", or both errors for a repository that GitHub did not serve.
Its "scanned_at" and the "observed_at" of each revision must lie in the declared scan window.
The window covers the snapshot time and starts after the published snapshot, so receipts
of an earlier scan cannot make a new snapshot look fresh. The time of this run is not used.

Pulse dates readiness entries by the snapshot time, so a new snapshot needs both the Pulse
archive and data/sync-base.json of the published one. Nothing is written without them. Run
pnpm pulse:archive on the clean checkout, the scan, then scripts/sync_baseline.py HEAD, then
this, and refresh the other Pulse inputs last.

Usage: python3 -m scripts.scan_coverage RECEIPT_DIRECTORY REVISIONS_JSON --since TIME --until TIME
"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import audit
from scripts.rescan import FOLLOWUPS, changes
from scripts.sync_baseline import compact
from verification.check import KEYS, average, verify_snapshot
from verification.runtime import score_fields

RETEST = re.compile(r"We tested |changed since the V2 test\.")
NOTE = "GitHub returned 404 during this scan. This result uses the last verified commit, {}."
SCANNER_NOTE = re.compile(re.escape(NOTE).replace(re.escape("{}"), "[0-9a-f]{8}"))
SNAPSHOTS = {"pq": "scoreboard", "constellation": "constellation"}
# These describe one reviewed commit, so a row scanned at another commit may lack them.
REVIEWED = ("no_reader", "source_only", "tx_lifecycle", "untested_reason", "library_test")
# The inputs of scripts/archive-pulse.ts that this script neither writes nor checks row by row.
PULSE_INPUTS = (
    "reviewed-retests", "reviewed-retest-history", "allbridge-reader", "resolved-dependencies",
    "validator-releases", "protocol-map", "project-updates", "infra-manifests",
    "afterglow-milestones",
)


def published_state():
    """The committed snapshot and everything that Pulse derives from it."""
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=audit.BASE_DIR, text=True)

    names = ("scoreboard", "sync-base", "pulse-history", *PULSE_INPUTS)
    return {"commit": git("rev-parse", "HEAD").strip(), **{n: json.loads(git("show", f"HEAD:data/{n}.json")) for n in names}}


def readiness_entries(base, scoreboard):
    """The dated entries that lib/sync.ts and lib/pulse.ts show for one snapshot, as (id suffix, date)."""
    older, at = {r["repo"]: r for r in base["repositories"]}, scoreboard["generated_at"]
    found = set()
    for row in map(compact, scoreboard["repos"]):
        kinds, before = [], older.get(row["repo"])
        if not before:
            kinds.append("repository added")
        else:
            if before["head_sha"] != row["head_sha"]:
                kinds.append("commit observed")
            if before["runtime_status"] != row["runtime_status"]:
                kinds.append("runtime status changed")
            for key in ("runtime_evidence", "library_test"):
                old, new = before.get(key), row[key]
                if old == new or (old and new and {**old, "tested_at": 0} == {**new, "tested_at": 0}):
                    continue
                kinds.append("runtime evidence retested" if key == "runtime_evidence" else "dependency retested" if old else "dependency evidence added")
        found |= {(hashlib.sha256(f"{at}/{row['repo']}/{kind}".encode()).hexdigest()[:20], at) for kind in kinds}
    return found


def require_pulse(published, current):
    """Refuse a snapshot that would lose published Pulse entries or show them again under its own date."""
    for name in PULSE_INPUTS:
        if current[name] != published[name]:
            raise ValueError(f"data/{name}.json changed before the coverage was recorded. Refresh the other Pulse inputs last")
    archive = {(e["id"], e["at"]): e for e in current["pulse-history"]["events"]}
    if len(archive) != len(current["pulse-history"]["events"]) or any(
        archive.get((e["id"], e["at"])) != e for e in published["pulse-history"]["events"]
    ):
        raise ValueError("The Pulse archive lost or changed a published entry")
    old, new, base = published["scoreboard"], current["scoreboard"], current["sync-base"]
    if new["generated_at"] == old["generated_at"]:
        if base != published["sync-base"] or list(map(compact, new["repos"])) != list(map(compact, old["repos"])):
            raise ValueError("The rows or the Sync baseline changed under the published snapshot date")
        return
    if datetime.fromisoformat(new["generated_at"]) < datetime.fromisoformat(old["generated_at"]):
        raise ValueError("The snapshot is older than the published one")
    if (base["base_commit"], base["base_at"], base["repositories"]) != (published["commit"], old["generated_at"], list(map(compact, old["repos"]))):
        raise ValueError("data/sync-base.json is not the published snapshot. Run scripts/sync_baseline.py HEAD")
    kept = {(i.rpartition("#update-")[2], at) for i, at in archive}
    if missing := readiness_entries(published["sync-base"], old) - kept:
        raise ValueError(f"The Pulse archive lacks {len(missing)} published entries. Run pnpm pulse:archive on the clean checkout first")


def exactly(rows, names, what):
    """Index records by repository. Refuse duplicate, unexpected and missing ones."""
    found = {}
    for row in rows:
        key = row["repo"].lower() if isinstance(row, dict) and isinstance(row.get("repo"), str) else None
        if key not in names:
            raise ValueError(f"{what}: unexpected repository {row.get('repo') if isinstance(row, dict) else row!r}")
        if key in found:
            raise ValueError(f"{what}: duplicate repository {row['repo']}")
        found[key] = row
    if missing := sorted(names - found.keys()):
        raise ValueError(f"{what}: missing {', '.join(missing)}")
    return found


def read_receipts(directory):
    receipts = []
    for path in sorted(directory.glob("*.json")):
        receipt = json.loads(path.read_text())
        if path.stem != str(receipt.get("repo")).replace("/", "__"):
            raise ValueError(f"{path.name}: receipt names {receipt.get('repo')}")
        receipts.append(receipt)
    return receipts


def moment(value, what):
    """Read an ISO time. A time without a zone cannot be compared."""
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        at = None
    if at is None or at.tzinfo is None:
        raise ValueError(f"{what}: no time with a zone")
    return at


def scan_window(since, until, generated_at, published_at):
    """Bind the declared window to the snapshot that it describes."""
    start, end = moment(since, "scan window start"), moment(until, "scan window end")
    snapshot, published = moment(generated_at, "snapshot"), moment(published_at, "published snapshot")
    if not start <= snapshot <= end:
        raise ValueError("The scan window does not cover the snapshot time")
    if snapshot != published and start <= published:
        raise ValueError("The scan window starts before the published snapshot")
    return start, end


def validate(rows, receipts, revisions, window):
    """Match one receipt and one revision to every row of both indexes before anything is counted."""
    names = {r["repo"].lower() for r in rows["pq"]}
    published = {index: exactly(rows[index], names, f"{index} snapshot") for index in SNAPSHOTS}
    receipts = exactly(receipts, names, "scan receipts")
    revisions = exactly(revisions, names, "revision receipts")
    for key in names:
        receipt, seen, row = receipts[key], revisions[key], published["pq"][key]
        if seen["recorded_sha"] != row["head_sha"] or seen["listed_branch"] != row["default_branch"]:
            raise ValueError(f"{row['repo']}: the revision receipt describes another row")
        for what, value in (("scan", receipt.get("scanned_at")), ("branch lookup", seen.get("observed_at"))):
            if not window[0] <= moment(value, f"{row['repo']} {what}") <= window[1]:
                raise ValueError(f"{row['repo']}: the {what} is outside the scan window")
        if seen["lookup"] == "unavailable":
            if seen["observed_sha"] or any(index in receipt for index in SNAPSHOTS):
                raise ValueError(f"{row['repo']}: scanned but unavailable")
            if "HTTP 404" not in receipt.get("pq_error", "") or "not found" not in receipt.get("constellation_error", ""):
                raise ValueError(f"{row['repo']}: no confirmed 404")
            continue
        if seen["lookup"] != "observed":
            raise ValueError(f"{row['repo']}: the branch lookup failed")
        for index, snapshot in SNAPSHOTS.items():
            new = receipt.get(index)
            if not new or f"{index}_error" in receipt:
                raise ValueError(f"{row['repo']}: no {index} scan")
            if new["repo"].lower() != key or new["checks"].keys() != set(KEYS[snapshot].split()):
                raise ValueError(f"{row['repo']}: the {index} scan belongs to another repository or index")
            if new["head_sha"] != seen["observed_sha"]:
                raise ValueError(f"{row['repo']}: the {index} scan is not of the observed commit")
        new = receipt["pq"]
        expected = score_fields(new["repo"], new["checks"], new["head_sha"])
        if any(new.get(field) != value for field, value in expected.items()):
            raise ValueError(f"{row['repo']}: the PQ score does not follow from its checks")
    return receipts, revisions


def difference(row, new, moves):
    """Why a fresh score is not the published one."""
    if new["score"] == row["score"]:
        return None
    notes = any(row.get(k) != new.get(k) for k in REVIEWED)
    if not (notes or moves):
        raise ValueError(f"{row['repo']}: unexplained score difference")
    return "checks and notes" if notes and moves else "notes" if notes else "checks"


def coverage(index, rows, receipts, revisions):
    """Compare published rows with validated fresh ones."""
    current, retained, unavailable = 0, [], []
    for row in rows:
        seen = revisions[row["repo"].lower()]
        if seen["lookup"] == "unavailable":
            unavailable.append({"repo": row["repo"], "recorded_sha": row["head_sha"]})
            continue
        new = receipts[row["repo"].lower()][index]
        moves = changes(row, new)
        if new["head_sha"] == row["head_sha"]:
            if moves or new["score"] != row["score"]:
                raise ValueError(f"{row['repo']}: the same commit gave another result")
            current += 1
            continue
        retained.append({
            "repo": row["repo"], "recorded_sha": row["head_sha"], "observed_sha": new["head_sha"],
            "held": moves, "score_difference": difference(row, new, moves),
        })
    scanned = current + len(retained)
    unpublished = sum(r["score_difference"] is not None for r in retained)
    return {
        "heads_checked_at": max(r["observed_at"] for r in revisions.values())[:19] + "Z",
        "indexed": len(rows),
        "scanned": scanned,
        "current": current,
        "fresh_scores_matching": scanned - unpublished,
        "fresh_scores_unpublished": unpublished,
        "unavailable": sorted(unavailable, key=lambda r: r["repo"].lower()),
        "retained": sorted(retained, key=lambda r: r["repo"].lower()),
    }


def label_availability(rows, found):
    """Use the note that both scanners write for a 404, and drop it once validated receipts show a recovery.

    Any other note was written by a person and stays. An unavailable row keeps the note that it has.
    """
    gone = {r["repo"] for r in found["unavailable"]}
    for row in rows:
        if row["repo"] in gone:
            row.setdefault("source_note", NOTE.format(row["short_sha"]))
        elif "scanner_inputs" not in row:
            # Whatever its note says, an archived row stands only while its repository is unavailable.
            raise ValueError(f"{row['repo']}: available again, but its archived row has no scanner inputs. Review and publish a fresh row first")
        elif SCANNER_NOTE.fullmatch(row.get("source_note") or ""):
            del row["source_note"]


def replace_together(files, scratch):
    """Rename staged files over their targets. If any rename fails, put every earlier file back.

    This is the same rollback as compat/run.py publish_reports, for files in more than one directory.
    """
    backups = {}
    for number, target in enumerate(files):
        if target.exists():
            backups[target] = scratch / f"{number}.old"
            shutil.copy2(target, backups[target])
    written = []
    try:
        for target, staged in files.items():
            staged.replace(target)
            written.append(target)
    except BaseException:
        for target in reversed(written):
            if target in backups:
                backups[target].replace(target)
            else:
                target.unlink()
        raise


def publish(receipts, revisions, followups, since, until):
    names = ("scoreboard", "sync-base", "pulse-history", *PULSE_INPUTS)
    published, saved = published_state(), {n: json.loads((audit.DATA_DIR / f"{n}.json").read_text()) for n in names}
    require_pulse(published, saved)
    window = scan_window(since, until, saved["scoreboard"]["generated_at"], published["scoreboard"]["generated_at"])
    data = {index: json.loads((audit.DATA_DIR / f"{name}.json").read_text()) for index, name in SNAPSHOTS.items()}
    rows = {index: snapshot["repos"] for index, snapshot in data.items()}
    receipts, revisions = validate(rows, receipts, revisions, window)
    for index, name in SNAPSHOTS.items():
        fresh = [r[index] for r in receipts.values() if index in r]
        verify_snapshot(name, {"repos": fresh, "total_repos": len(fresh), "avg_score": average(fresh)})
    found = {index: coverage(index, rows[index], receipts, revisions) for index in SNAPSHOTS}
    dates = [r[k]["tested_at"] for r in rows["pq"] for k in ("runtime_evidence", "library_test") if r.get(k)]
    found["pq"]["runtime"] = {
        "tests_rerun": 0,
        "earliest_tested_at": min(dates),
        "latest_tested_at": max(dates),
        "retest_due": sorted({f["repo"] for f in followups if RETEST.search(f["reason"])}, key=str.lower),
    }
    for index in SNAPSHOTS:
        label_availability(rows[index], found[index])
    con = data["constellation"]
    con.pop("scan_coverage", None)
    con["scan_coverage"] = found["constellation"]
    # Build and verify all three files away from the published ones, on the same filesystem.
    with tempfile.TemporaryDirectory(dir=audit.DATA_DIR, prefix=".coverage-") as directory:
        stage = Path(directory)
        shutil.copy2(audit.DATA_DIR / "scoreboard.json", stage)
        audit.write_reports(rows["pq"], datetime.fromisoformat(data["pq"]["generated_at"]), found["pq"], stage)
        staged = stage / "constellation.json"
        staged.write_text(json.dumps(con, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        verify_snapshot("constellation", json.loads(staged.read_text()))
        replace_together({
            audit.DATA_DIR / "scoreboard.json": stage / "scoreboard.json",
            audit.BASE_DIR / "AUDIT_SUMMARY.md": stage / "AUDIT_SUMMARY.md",
            audit.DATA_DIR / "constellation.json": staged,
        }, stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("revisions", type=Path)
    parser.add_argument("--since", required=True, metavar="TIME", help="start of this scan, as an ISO time with a zone")
    parser.add_argument("--until", required=True, metavar="TIME", help="end of this scan, after its last receipt and the snapshot time")
    args = parser.parse_args()
    publish(read_receipts(args.receipts), json.loads(args.revisions.read_text()), json.loads(FOLLOWUPS.read_text()), args.since, args.until)


if __name__ == "__main__":
    main()
