"""Answer a rescore request from its GitHub issue. Compare one indexed repository with its published rows.

The issue is data. Only its Repository field is read, and it can only select a row of the
published index. The branch, the URL and the scanner come from this repository. Upstream code
is read, never executed.

admit   runs for one request at a time. It reads the issue, our earlier answers and the listed branch
        tip, then saves its decision in one comment before the next request is read.
scan    reads the two source scans. It refuses them unless the branch is still at that commit, and it
        has no write access.
report  checks the result again and updates the same comment. Nothing closes, labels or edits an issue.

Nothing here writes data/ or changes a published score. A person does that through a reviewed
pull request, as described in README.md.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import rescan  # noqa: E402
from scripts.check_public import findings  # noqa: E402
from verification.check import KEYS  # noqa: E402

INDEXES = {"pq": ("scoreboard", "Post-quantum"), "constellation": ("constellation", "Constellation")}
LABELS = {
    "off_curve": "Off-curve accounts",
    "wire_limit": "Transaction size limits",
    "crypto_assumptions": "Signature abstraction",
    "txv2_config": "TxV2 fees and compute",
    "sdk_readiness": "SDK readiness",
    "fee_efficiency": "Fee efficiency",
    "dynamic_compute": "Dynamic compute budgets",
    "expiry_retry": "Expiry and retry handling",
    "routing": "Multi-proposer routing",
    "bundle_ordering": "Bundle ordering",
}
# A row scanned at another commit may lose one of these. Only a person can move them.
REVIEWED = ("no_reader", "source_only", "tx_lifecycle", "untested_reason", "library_test", "runtime_evidence")
STATUSES = {"PASS", "PARTIAL", "FAIL", "UNOBSERVED"}
RESULTS = ("unchanged", "changed", "held", "unavailable")
REFUSED = ("invalid", "throttled", "duplicate", "reused")
STATES = (*RESULTS, *REFUSED, "scanning", "failed")
RUNTIME = ("none", "saved", "newer_release", "retest", "unknown")

# Both headings come from .github/ISSUE_TEMPLATE/rescore.yml. Other issues are left alone.
HEADINGS = ("### Repository", "### Release or commit")
FIELD = re.compile(r"^### Repository[ \t]*\r?\n\s*([^\r\n]{1,200})", re.M)
BOT = "github-actions[bot]"
MARKER = re.compile(r"\A<!-- solpq-rescore (\{[^\r\n]{1,2000}\}) -->\r?\n")
SHA = re.compile(r"[0-9a-f]{40}")
KEY = re.compile(r"[0-9a-f]{64}")

AUTHOR_LIMIT = 3  # scans for one account in a day
TOTAL_LIMIT = 20  # scans for everyone in a day
DAY = timedelta(days=1)
RUNNING = timedelta(hours=2)  # after this a scan without a result no longer blocks another one
MEMORY = timedelta(days=90)  # how far back an identical result is reused
# A new version of any of these can change a result, so an older answer is not reused.
SCANNER = ("audit.py", "constellation.py", "verification", "compat", "scripts/rescan.py", "scripts/rescore.py",
           "data/size-rules.json", "data/scoreboard.json", "data/constellation.json")


def published():
    """The published rows of both indexes, by lowercase repository name."""
    return {
        index: {r["repo"].lower(): r for r in json.loads((ROOT / f"data/{name}.json").read_text())["repos"]}
        for index, (name, _) in INDEXES.items()
    }


def fingerprint():
    """One digest for the committed scanner and the published rows."""
    tree = subprocess.check_output(["git", "ls-tree", "HEAD", "--", *SCANNER], cwd=ROOT)
    return hashlib.sha256(tree).hexdigest()


def moment(value):
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("Expected a time with a zone")
    return at


def is_request(issue):
    body = issue.get("body") or ""
    return "pull_request" not in issue and all(h in body for h in HEADINGS)


def requested(body, rows):
    """The indexed repository that the form names, or None. URLs, refs and other text never match."""
    found = FIELD.search(body or "")
    row = rows["pq"].get(found[1].strip().lower()) if found else None
    return row["repo"] if row else None


def receipt(comment, rows):
    """The saved state in one of our own comments. Everyone else's text is ignored."""
    user = comment.get("user") or {}
    if user.get("login") != BOT or user.get("type") != "Bot":
        return None
    if not (found := MARKER.match(comment.get("body") or "")):
        return None
    try:
        saved = json.loads(found[1])
        number = int(comment["issue_url"].rsplit("/", 1)[1])
        updated = moment(comment["updated_at"])
        if not isinstance(saved, dict) or saved.get("state") not in STATES or type(saved.get("by")) is not int:
            return None
        repo, sha, key, admitted, runtime = (saved.get(k) for k in ("repo", "sha", "key", "admitted", "runtime"))
        if runtime not in (None, *RUNTIME):
            return None
        if admitted is not None:
            moment(admitted)
    except (ValueError, TypeError, KeyError, IndexError):
        return None
    if repo is not None and not isinstance(repo, str):
        return None
    if repo is not None and repo.lower() not in rows["pq"]:
        repo = None  # It left the index. Its scan still counts.
    if any(v is not None and not (isinstance(v, str) and p.fullmatch(v)) for v, p in ((sha, SHA), (key, KEY))):
        return None
    return {"issue": number, "comment": comment["id"], "updated": updated, "state": saved["state"], "repo": repo,
            "sha": sha, "key": key, "by": saved["by"], "admitted": admitted, "runtime": runtime}


def release_state(row):
    """What we can say now about the saved V2 test. A failed lookup is unknown."""
    if not row.get("runtime_evidence"):
        return "none"
    try:
        return "newer_release" if rescan.release(row) else "saved"
    except Exception as error:  # noqa: BLE001
        print(f"Release lookup failed: {type(error).__name__}", file=sys.stderr)
        return "unknown"


def decide(issue, receipts, rows, key, head, now, manual=False):
    """Choose what happens to one request.

    Admission runs one request at a time and saves each answer before the next one starts. So only
    our own receipts count here. The text of another issue never does, because its author can edit it.
    A maintainer who starts the workflow by hand passes the limits, never the index check.
    """
    number = issue["number"]
    others = [r for r in receipts if r["issue"] != number]
    # Starting a request again does not charge its author twice.
    admitted = next((r["admitted"] for r in receipts if r["issue"] == number), None)
    base = {"issue": number, "repo": None, "sha": None, "key": key, "by": issue["user"]["id"], "admitted": admitted,
            "earlier": None, "runtime": None, "checked": now.strftime("%Y-%m-%d")}
    if not is_request(issue):
        return {**base, "state": "ignored"}
    if not (repo := requested(issue["body"], rows)):
        return {**base, "state": "invalid"}
    base["repo"] = repo

    def earlier(found, state):
        last = max(found, key=lambda r: r["updated"])
        return {**base, "state": state, "earlier": {
            "issue": last["issue"], "state": last["state"], "on": last["updated"].strftime("%Y-%m-%d")}}

    try:
        sha = head(rows["pq"][repo.lower()])
    except Exception:  # noqa: BLE001 Any failure means that nothing was checked.
        return {**base, "state": "failed"}
    if sha is None:
        return {**base, "state": "unavailable"}
    if not SHA.fullmatch(sha):
        return {**base, "state": "failed"}
    base["sha"] = sha
    if not manual:
        same = [r for r in others if (r["repo"], r["sha"]) == (repo, sha)]
        running = [r for r in same if r["state"] == "scanning" and now - r["updated"] < RUNNING]
        if running:
            return earlier(running, "duplicate")
        done = [
            r for r in same
            if r["key"] == key and r["state"] in ("unchanged", "changed", "held") and now - r["updated"] < MEMORY
        ]
        if done:
            # The source result still applies, and so does a retest that this commit needs.
            # Releases can appear without a commit, so look them up again.
            retest = any(r["runtime"] == "retest" for r in done)
            return {**earlier(done, "reused"), "runtime": "retest" if retest else release_state(rows["pq"][repo.lower()])}
        recent = [r for r in others if r["admitted"] and now - moment(r["admitted"]) < DAY]
        if len(recent) >= TOTAL_LIMIT or sum(r["by"] == base["by"] for r in recent) >= AUTHOR_LIMIT:
            return {**base, "state": "throttled"}
    return {**base, "state": "scan", "admitted": admitted or now.isoformat(timespec="seconds")}


def compare(index, old, new, sha, retest=None):
    """Published and scanned results of one index. Raise unless the scan is of the expected source."""
    keys = KEYS[INDEXES[index][0]].split()
    if new["repo"].lower() != old["repo"].lower():
        raise ValueError("GitHub served another repository")
    if new["head_sha"] != sha:
        raise ValueError("The branch moved during the scan")
    if not new["files_scanned"] or set(new["checks"]) != set(keys):
        raise ValueError("The scan is incomplete")
    before, after = rescan.results(old), rescan.results(new)
    checks = [[k, *before[k], *after[k]] for k in keys if before[k] != after[k]]
    sending = bool(old.get("no_client")) != bool(new.get("no_client"))
    differs = bool(checks) or sending or old["score"] != new["score"]
    held = False
    if index == "pq":
        lost = any(old.get(k) and not new.get(k) for k in REVIEWED)
        # The rule that rescan.py applies before it publishes a row.
        uncovered = any(old.get(k) for k in ("no_reader", "library_test", "untested_reason")) and not any(
            new.get(k) for k in ("no_reader", "untested_reason", "runtime_evidence"))
        held = bool(differs and (retest or lost or uncovered))
    return {
        "state": "held" if held else "changed" if differs else "unchanged",
        "recorded": old["head_sha"], "before": old["score"], "after": new["score"],
        "checks": checks, "sending": sending,
    }


def scan(repo, sha, rows):
    """Compare both indexes at one commit. A part that fails is reported as failed, never as unchanged."""
    found, runtime = {}, "none"
    row = rows["pq"][repo.lower()]
    binary = None

    def attempt(what, work):
        try:
            return work()
        except Exception as error:  # noqa: BLE001
            # Upstream text stays out of the public log.
            print(f"{what} failed: {type(error).__name__}", file=sys.stderr)
            return None

    def fresh(index, old):
        nonlocal binary, runtime
        # Scan a published commit too. The scanner or saved evidence may have changed since.
        binary = binary or rescan.extractor()
        if index == "constellation":
            return compare(index, old, rescan.constellation.scan_repo(old, None, binary), sha)
        item = next(i for i in rescan.audit.REPOS if i[1].lower() == repo.lower())
        new, retest = rescan.scan_pq(item, binary)
        if retest:
            runtime = "retest"
        return compare(index, old, new, sha, retest)

    for index in INDEXES:
        if old := rows[index].get(repo.lower()):
            found[index] = attempt(f"{index} scan", lambda i=index, o=old: fresh(i, o)) or {"state": "failed", "recorded": old["head_sha"], "before": old["score"]}
    if runtime == "none":
        runtime = release_state(row)
    states = {f["state"] for f in found.values()}
    state = next(s for s in ("failed", "held", "changed", "unchanged") if s in states)
    checked = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return {"repo": repo, "sha": sha, "state": state, "runtime": runtime, "checked": checked, "indexes": found}


def check_date(value):
    if not isinstance(value, str) or datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d") != value:
        raise ValueError("Unexpected date")


def check_decision(value, rows):
    """Accept only the values that admission can produce."""
    if not isinstance(value, dict) or set(value) != {
            "issue", "state", "repo", "sha", "key", "by", "admitted", "earlier", "runtime", "checked"}:
        raise ValueError("Unexpected decision")
    if value["state"] not in (*REFUSED, "scan", "unavailable", "failed") or type(value["issue"]) is not int or type(value["by"]) is not int:
        raise ValueError("Unexpected decision state")
    if value["repo"] is not None and rows["pq"].get(value["repo"].lower(), {}).get("repo") != value["repo"]:
        raise ValueError("The decision names no indexed repository")
    if (value["repo"] is None) != (value["state"] == "invalid"):
        raise ValueError("The decision has no repository")
    if value["sha"] is not None and not SHA.fullmatch(value["sha"]) or not KEY.fullmatch(value["key"]):
        raise ValueError("The decision has no valid commit")
    if value["state"] in ("scan", "reused") and not value["sha"]:
        raise ValueError("The decision has no commit")
    if value["admitted"] is not None:
        moment(value["admitted"])
    elif value["state"] == "scan":
        raise ValueError("The scan was not admitted")
    check_date(value["checked"])
    if (value["earlier"] is not None) != (value["state"] in ("duplicate", "reused")):
        raise ValueError("The decision has no earlier request")
    if value["earlier"] is not None:
        if set(value["earlier"]) != {"issue", "state", "on"} or type(value["earlier"]["issue"]) is not int or value["earlier"]["state"] not in STATES:
            raise ValueError("Unexpected earlier request")
        check_date(value["earlier"]["on"])
    if value["runtime"] not in (RUNTIME if value["state"] == "reused" else (None,)):
        raise ValueError("Unexpected runtime state")
    return value


def check_result(value, decision, rows):
    """Accept only a complete result for the decided commit that agrees with the published rows."""
    if not isinstance(value, dict) or set(value) != {"repo", "sha", "state", "runtime", "checked", "indexes"}:
        raise ValueError("Unexpected result")
    if (value["repo"], value["sha"]) != (decision["repo"], decision["sha"]) or value["runtime"] not in RUNTIME:
        raise ValueError("The result describes another request")
    check_date(value["checked"])
    key = decision["repo"].lower()
    if set(value["indexes"]) != {i for i in INDEXES if key in rows[i]}:
        raise ValueError("The result misses an index")
    for index, found in value["indexes"].items():
        old = rows[index][key]
        if (found["recorded"], found["before"]) != (old["head_sha"], old["score"]):
            raise ValueError("The published row changed")
        if found["state"] == "failed":
            if set(found) != {"state", "recorded", "before"}:
                raise ValueError("Unexpected failed index")
            continue
        if set(found) != {"state", "recorded", "before", "after", "checks", "sending"} or found["state"] not in ("unchanged", "changed", "held"):
            raise ValueError("Unexpected index result")
        if type(found["after"]) is not int or not 0 <= found["after"] <= 100 or type(found["sending"]) is not bool:
            raise ValueError("Unexpected score")
        saved, seen = rescan.results(old), set()
        for name, status, points, new_status, new_points in found["checks"]:
            if name not in saved or name in seen or (status, points) != tuple(saved[name]):
                raise ValueError("Unexpected check")
            if new_status not in STATUSES or type(new_points) is not int or not 0 <= new_points <= 20:
                raise ValueError("Unexpected check result")
            seen.add(name)
        differs = bool(found["checks"]) or found["sending"] or found["after"] != found["before"]
        if differs == (found["state"] == "unchanged"):
            raise ValueError("The state does not follow from the differences")
    states = {f["state"] for f in value["indexes"].values()}
    if value["state"] != next((s for s in ("failed", "held", "changed", "unchanged") if s in states), None):
        raise ValueError("The state does not follow from the indexes")
    return value


TITLES = {
    "scanning": "Scanning",
    "unchanged": "Unchanged",
    "changed": "Changed, waiting for review",
    "held": "Held for evidence",
    "unavailable": "Unavailable",
    "failed": "Not checked",
    "invalid": "Not in the index",
    "throttled": "Not started, daily limit reached",
    "duplicate": "Already being scanned",
    "reused": "Already scanned",
}
TEXT = {
    "scanning": "We are reading both source scans at this commit. This comment will show the result.",
    "unchanged": "Both indexes give the published results at this commit.",
    "changed": "The scan differs from the published row. The published score stays as it is until a person reviews the difference.",
    "held": "The source differs, but the saved V2 test or source review covers an older commit. A person has to renew that evidence before the score can move.",
    "unavailable": "GitHub does not serve the listed branch to us. It may be private, renamed or deleted. The published row stays at its last verified commit.",
    "failed": "At least one step did not finish, or the branch moved during the scan, so this is not a result. The published score stays as it is. A maintainer can start the scan again.",
    "invalid": "The Repository field must name one indexed repository as `owner/repo`. Find yours on [SolPQ](https://solpq.xyz/#repositories), then open a request from its report.",
    "throttled": f"We start up to {AUTHOR_LIMIT} scans per account and {TOTAL_LIMIT} in total per day. A maintainer can still start this one.",
    "duplicate": "Another request for this commit is still running.",
    "reused": "An earlier request read this same commit with the same scanner. Its source result still applies.",
}


def runtime_text(state, row, checked):
    """Date every statement about the V2 test. A lookup describes its own day, not the day of reading."""
    if state == "none":
        return "There is no saved V2 runtime test of this project's own code."
    test = row.get("runtime_evidence")
    if not test:
        return "The saved V2 evidence does not cover this commit. It needs a retest."
    saved = f"The saved V2 runtime test covers `{test['package']} {test['version']}` and ran on {test['tested_at'][:10]}. This request did not repeat it."
    return saved + {
        "saved": "",
        "newer_release": f" A newer stable release was out on {checked}, so it needs a retest.",
        "retest": " It does not cover this commit and needs a retest.",
        "unknown": f" We could not look up newer releases on {checked}.",
    }[state]


def differences(result):
    """One short block per index. Lists wrap on a phone, where GitHub cuts off wide tables."""
    lines = []
    for index, found in result["indexes"].items():
        name, state = INDEXES[index][1], found["state"]
        word = {"failed": "Not checked", "held": "Held", "changed": "Needs review", "unchanged": "Unchanged"}[state]
        if state == "failed":
            score = f"{found['before']}/100 published"
        elif state == "unchanged":
            score = f"{found['after']}/100"
        else:
            score = f"{found['before']}/100 → {found['after']}/100" + (" provisional" if state == "held" else "")
        lines += [f"**{name}: {word}**<br>{score}", ""]
        items = [
            f"- {LABELS[name]}<br>{status.capitalize()} {points}/20 → {new_status.capitalize()} {new_points}/20"
            for name, status, points, new_status, new_points in found.get("checks", [])
        ]
        if found.get("sending"):
            items.append("- Sending code<br>The scan disagrees with the published row. This decides whether the project counts in the average.")
        if state in ("changed", "held") and not items:
            items.append("- The checks agree. A reviewed note covers only the published commit.")
        lines += [*items, ""] if items else []
    return lines


def render(decision, result, rows, run_url, phase="final"):
    """The whole comment, built from the index, enumerations, commit hashes, dates and numbers only."""
    state = decision["state"]
    if state == "scan":
        state = "scanning" if phase == "start" else result["state"] if result else "failed"
    repo, sha = decision["repo"], decision["sha"]
    row = rows["pq"][repo.lower()] if repo else None
    saved = {"state": state, **{k: decision[k] for k in ("repo", "sha", "key", "by", "admitted")},
             "runtime": result["runtime"] if result and phase == "final" else decision["runtime"]}
    lines = [f"<!-- solpq-rescore {json.dumps(saved, separators=(',', ':'))} -->", f"### {TITLES[state]}", ""]
    if repo:
        commit = f"<br>Commit [`{sha[:8]}`](https://github.com/{repo}/commit/{sha})" if sha else ""
        lines += [f"[{repo}](https://solpq.xyz/repositories/{repo.lower()}/){commit}", ""]
    lines += [TEXT[state], ""]
    if found := decision["earlier"]:
        lines += [f"See #{found['issue']}: {TITLES[found['state']]}, {found['on']}.", ""]
    if state == "reused":
        lines += [runtime_text(decision["runtime"], row, decision["checked"]), ""]
    if result and phase == "final":
        lines += differences(result)
        bases = sorted({f["recorded"] for f in result["indexes"].values()} - {sha})
        if state == "unchanged" and not bases:
            lines += ["The published rows already cover this commit.", ""]
        for base in bases:
            lines += [f"[Compare `{base[:8]}` with `{sha[:8]}`](https://github.com/{repo}/compare/{base}...{sha})", ""]
        lines += [runtime_text(result["runtime"], row, result["checked"]), ""]
    if state in ("changed", "held"):
        lines += ["**Next:** A person reads the changed source and publishes accepted results in a signed pull request.", ""]
    elif state in ("unchanged", "reused"):
        lines += ["**Next:** If a result looks wrong, reply with the check and the source lines so that a person can review it.", ""]
    lines.append(f"<sub>This comment changes no score. [Scan log]({run_url})</sub>")
    return "\n".join(lines) + "\n"


def api(path, *args, payload=None):
    run = subprocess.run(
        ["gh", "api", path, *args, *(["--input", "-"] if payload is not None else [])],
        input=json.dumps(payload) if payload is not None else None,
        capture_output=True, text=True, timeout=120,
    )
    if run.returncode:
        raise RuntimeError(f"GitHub API request failed: {path.split('?')[0]}")
    return json.loads(run.stdout)


def pages(path):
    return [item for page in api(path, "--paginate", "--slurp") for item in page]


def post(slug, number, body, rows, call=api, wait=time.sleep):
    """Write one comment per issue. Look for it again before each attempt, so a lost reply adds no copy."""
    if any(findings("comment.md", body.encode(), public=True)):
        raise ValueError("The comment failed the publication check")
    for delay in (5, 20, None):
        try:
            listed = call(f"repos/{slug}/issues/{number}/comments?per_page=100", "--paginate", "--slurp")
            mine = [r for page in listed for c in page if (r := receipt(c, rows))]
            if mine:
                return call(f"repos/{slug}/issues/comments/{mine[0]['comment']}", "-X", "PATCH", payload={"body": body})
            return call(f"repos/{slug}/issues/{number}/comments", "-X", "POST", payload={"body": body})
        except (RuntimeError, subprocess.SubprocessError):
            if delay is None:
                raise
            wait(delay)


def saved_receipts(slug, rows, now, call=pages):
    since = (now - MEMORY).strftime("%Y-%m-%dT%H:%M:%SZ")
    comments = call(f"repos/{slug}/issues/comments?sort=created&direction=desc&since={since}&per_page=100")
    return [r for c in comments if (r := receipt(c, rows))]


def confirm(read, decision, wait=time.sleep):
    """Keep our turn until the list that the next request reads has this answer. Otherwise nothing may scan."""
    state = "scanning" if decision["state"] == "scan" else decision["state"]
    for delay in (2, 5, 15, None):
        if any((r["issue"], r["state"], r["sha"], r["admitted"]) == (decision["issue"], state, decision["sha"], decision["admitted"]) for r in read()):
            return
        if delay is not None:
            wait(delay)
    raise RuntimeError("The saved decision is not visible yet")


def output(**values):
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        for name, value in values.items():
            file.write(f"{name}={value if isinstance(value, str) else json.dumps(value, separators=(',', ':'))}\n")


def stopped(slug, number, rows, now):
    """Admission stopped without a decision. Return None if there is nothing to say on this issue."""
    listed = api(f"repos/{slug}/issues/{number}/comments?per_page=100", "--paginate", "--slurp")
    old = next((r for page in listed for c in page if (r := receipt(c, rows))), None)
    # A finished answer stays. An issue that is not a request, such as a dispute, gets no comment.
    if old["state"] in (*RESULTS, "reused") if old else not is_request(api(f"repos/{slug}/issues/{number}")):
        return None
    old = old or {}
    return {"issue": number, "state": "failed", "key": old.get("key") or fingerprint(), "by": old.get("by", 0),
            **{k: old.get(k) for k in ("repo", "sha", "admitted")},
            "earlier": None, "runtime": None, "checked": now.strftime("%Y-%m-%d")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("admit").add_argument("--manual", action="store_true")
    commands.add_parser("scan")
    commands.add_parser("report")
    args = parser.parse_args(argv)
    rows, now, text = published(), datetime.now(timezone.utc), os.environ.get("DECISION")

    if args.command == "scan":
        decision = check_decision(json.loads(text), rows)
        if decision["state"] != "scan":
            raise SystemExit("This request has no scan")
        result = scan(decision["repo"], decision["sha"], rows)
        output(result=result)
        print(json.dumps(result, indent=2))
        return 0

    slug, number = os.environ["GITHUB_REPOSITORY"], int(os.environ["ISSUE"])
    run_url = f"https://github.com/{slug}/actions/runs/{int(os.environ['GITHUB_RUN_ID'])}"
    if args.command == "admit":
        issue = api(f"repos/{slug}/issues/{number}")
        if not is_request(issue):
            output(state="ignored")
            return 0
        decision = check_decision(
            decide(issue, saved_receipts(slug, rows, now), rows, fingerprint(), rescan.head, now, args.manual), rows)
        body = render(decision, None, rows, run_url, "start")
        post(slug, number, body, rows)
        # Nothing scans without a visible receipt, so set the outputs last.
        confirm(lambda: saved_receipts(slug, rows, now), decision)
        output(decision=decision, state=decision["state"])
    else:
        decision = check_decision(json.loads(text), rows) if text else stopped(slug, number, rows, now)
        if decision is None:
            print("Admission stopped. The issue was left alone.", file=sys.stderr)
            return 1
        if decision["issue"] != number:
            raise SystemExit("The decision belongs to another issue")
        result = None
        if decision["state"] == "scan" and os.environ.get("RESULT"):
            try:
                result = check_result(json.loads(os.environ["RESULT"]), decision, rows)
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                print(f"The scan result was refused: {type(error).__name__}", file=sys.stderr)
        body = render(decision, result, rows, run_url)
        post(slug, number, body, rows)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(summary).write_text(body, encoding="utf-8")
    state = json.loads(MARKER.match(body)[1])["state"]
    print(state)
    # A step that did not finish should also turn the run red.
    return int(state == "failed")


if __name__ == "__main__":
    sys.exit(main())
