"""Check a rescan receipt against the original GitHub run, without refreshing any repository."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import hashlib
import io
import json
import stat
import subprocess
import sys
import zipfile

from scripts.rescan import _public_label, _valid_sha

MAX_ARCHIVE = 8 * 1024 * 1024
MAX_RECEIPT = 2 * 1024 * 1024
REPO = "vardekxyz/solana-pq-readiness"


class InvalidReceipt(ValueError):
    """Only raise with safe diagnostics. Never echo artifact values."""


def utc(value):
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != timedelta(0):
        raise InvalidReceipt("expected a UTC timestamp")
    return stamp


def compare(rows, receipts, start, end):
    if not rows or not isinstance(receipts, list) or len(receipts) != len(rows):
        raise InvalidReceipt("receipt length does not match the input inventory")
    if len({row["repo"].casefold() for row in rows}) != len(rows):
        raise InvalidReceipt("duplicate input repository")
    lookups, comparisons = Counter(), Counter()
    # lookup_heads preserves input order even when names are redacted or workers finish out of order.
    for i, (row, receipt) in enumerate(zip(rows, receipts, strict=True), 1):
        if not isinstance(receipt, dict):
            raise InvalidReceipt(f"expected a receipt object at row {i}")
        lookup, observed = receipt["lookup"], receipt["observed_sha"]
        if lookup == "observed":
            if not _valid_sha(observed):
                raise InvalidReceipt(f"invalid observed revision at row {i}")
        elif lookup not in ("failed", "unavailable") or observed is not None:
            raise InvalidReceipt(f"inconsistent lookup at row {i}")
        stamp = receipt["observed_at"]
        if not start <= utc(stamp) < end + timedelta(seconds=1):
            raise InvalidReceipt(f"observation outside the run at row {i}")
        pin = row.get("head_sha")
        if not _valid_sha(pin):
            pin, comparison = None, "missing_baseline"
        elif observed is None:
            comparison = "unknown"
        else:
            comparison = "equal" if pin == observed else "different"
        if receipt != {
            "repo": _public_label(row["repo"]), "listed_branch": _public_label(row["default_branch"]),
            "recorded_sha": pin, "observed_sha": observed, "lookup": lookup,
            "comparison": comparison, "observed_at": stamp,
        }:
            raise InvalidReceipt(f"inventory or comparison mismatch at row {i}")
        lookups[lookup] += 1
        comparisons[comparison] += 1
    return {"rows": len(rows), "lookups": lookups, "comparisons": comparisons}


LEGACY_ID = 1503729877


def github(path, *, legacy=False):
    base = f"repositories/{LEGACY_ID}" if legacy else f"repos/{REPO}"
    return subprocess.check_output(
        ["gh", "api", "--hostname", "github.com", f"{base}/{path}", "-H", "Accept: application/vnd.github.raw+json"],
        stderr=subprocess.DEVNULL, timeout=60,
    )


def verify(run_id, *, legacy=False):
    def read(endpoint):
        return github(endpoint, legacy=True) if legacy else github(endpoint)

    path = f"actions/runs/{run_id}"
    run = json.loads(read(path))
    sha = run["head_sha"]
    repo = run["repository"]
    matches = (repo["id"] == LEGACY_ID if legacy else
               repo["id"] != LEGACY_ID and repo["full_name"] == REPO)
    if (run["id"] != run_id or not matches or not _valid_sha(sha)
            or run["event"] not in ("workflow_dispatch", "schedule") or run["head_branch"] != "main"
            or run["path"] != ".github/workflows/rescan.yml" or run["status"] != "completed"):
        raise InvalidReceipt("expected a completed manual or historical scheduled main rescan")
    listing = json.loads(read(path + "/artifacts?name=rescan"))
    if listing["total_count"] != 1 or len(listing["artifacts"]) != 1:
        raise InvalidReceipt("expected exactly one rescan artifact")
    artifact = listing["artifacts"][0]
    source = artifact["workflow_run"]
    if (artifact["name"] != "rescan" or artifact["expired"] or source["id"] != run_id
            or source["head_sha"] != sha or source["repository_id"] != run["repository"]["id"]):
        raise InvalidReceipt("expired or mismatched artifact")
    if not 0 < artifact["size_in_bytes"] <= MAX_ARCHIVE or not artifact.get("digest"):
        raise InvalidReceipt("invalid artifact size or missing digest")
    archive = read(f"actions/artifacts/{artifact['id']}/zip")
    digest = "sha256:" + hashlib.sha256(archive).hexdigest()
    if digest != artifact["digest"] or len(archive) != artifact["size_in_bytes"]:
        raise InvalidReceipt("artifact digest mismatch")
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        if bundle.namelist().count("revisions.json") != 1:
            raise InvalidReceipt("expected exactly one revisions.json")
        member = bundle.getinfo("revisions.json")
        # Some ZIP writers store permissions only, with no Unix file type.
        if (member.orig_filename != member.filename or member.flag_bits & 1 or member.external_attr & 0x10
                or stat.S_IFMT(member.external_attr >> 16) not in (0, stat.S_IFREG)
                or not 0 < member.file_size <= MAX_RECEIPT):
            raise InvalidReceipt("expected a bounded, unencrypted regular receipt")
        receipts = json.loads(bundle.read(member))
    # The scoreboard inside a changed artifact is the output, not the input.
    rows = json.loads(read(f"contents/data/scoreboard.json?ref={sha}"))["repos"]
    summary = compare(rows, receipts, utc(run["run_started_at"]), utc(artifact["created_at"]))
    return dict(summary, run=run_id, conclusion=run["conclusion"], head=sha, artifact=artifact["id"], digest=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_id", type=int)
    try:
        parser.add_argument("--legacy", action="store_true", help="Use the original repository ID")
        args = parser.parse_args()
        summary = verify(args.run_id, legacy=args.legacy)
    except InvalidReceipt as exc:
        sys.exit(f"Revision check failed: {exc}")
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile):
        sys.exit("Revision check failed: inaccessible or malformed run data")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
