"""Orca-side dispatch and recovery. No timer, automatic retries or publication."""
import argparse
import csv
import datetime as dt
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from scripts.paired_scan import (ITEMS, LIMIT, REPO, WORKFLOW, batch, digest, encode,
                                 extract_diagnostic, require, trusted, validate)

WORKFLOW_SHA256 = "68b9c2eafd3357cb72da20a8e11e0fff8729b66bd37293c571d98c1dd0e2289c"
JAN1_MANIFEST = "80a67c4fe7ac28e7cd5aa51b6d5a877c268ff7a9d419920cf6855ee6500b164b"
EMPTY_REQUEST = "4e11686a0935e3f022f5983db36ee9d1f80a2f8fdccc84bb1076899736a4eb9f"
EMPTY_RUN = 53116177400
QUALIFIED_MAIN = "8005e79f7bbb908c49348cc27dd9d30d37e285de"
JAN1_MAIN = "b542cf4f29716ffdb4e830f52ba62fb00991e13d"
JAN1_HISTORY = "77ee4a70f67ab986a1b41fe53ccb14fcc3a6f8d669328d95821fb5adfbc0e609"
PLUGIN = ["jup-ag/plugin", "fa6f76813817f031af61c60319f43695a9d7abcc"]
PLUGIN_REQUEST = "2a45175c1afe192c6c6f6c7b96de5db28226b8131b340ac99b813f4a7f628d93"
PLUGIN_CHECKPOINT = "146c332a2c91a8b41aaaf9f7998738b9cb1f78f3956a4b803114e6b37ce806a5"
DEFER_MAIN = "c5bcb0facf93c5481d2ea9d29b25d419bae4235d"
SEALED_HISTORY = "9be12c7b3d2fe7c168200c0a0bad85bf01acf60f641b65aed086e7f630b89022"
FINAL_CHECKPOINT = "6fa2ea959e1ea567f084fc84a7b256099e9d6844c3623c9cd06b02a7a1df0b1f"
# Shared across checkout and ledger copies on the sole operator's host.
RETRY_CLAIM = Path.home() / ".local" / "state" / ("solpq-once-" + PLUGIN_CHECKPOINT)
API = "repos/" + REPO
FLOW = API + "/actions/workflows/" + Path(WORKFLOW).name


def api(endpoint, payload=None):
    cmd = ["gh", "api", "--hostname", "github.com", endpoint]
    if payload is not None:
        cmd += ["--method", "POST", "--input", "-"]
    raw = subprocess.check_output(cmd, input=None if payload is None else encode(payload).encode(),
                                  timeout=45)
    return json.loads(raw or b"null")


def verify_cost(workflow):
    # The reviewed blob is additionally pinned by the operator at dispatch.
    require(re.findall(r"(?m)^\s*runs-on: (.+)$", workflow) == ["ubuntu-26.04"])
    require(re.findall(r"(?m)^\s*- uses: (\S+)", workflow) ==
            ["actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"])
    require(not re.search(r"cache|artifact|packages:|self-hosted|blacksmith|schedule:", workflow, re.I))


def preflight(sha, workflow_digest, free_on):
    # The operator must confirm today's public standard-runner pricing and
    # absence of ancillary billable services. Never consume a private allowance.
    require(free_on == dt.datetime.now(ZoneInfo("Europe/Berlin")).date().isoformat())
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(head == sha and not subprocess.check_output(["git", "status", "--porcelain"]))
    source = Path(WORKFLOW).read_bytes()
    require(hashlib.sha256(source).hexdigest() == workflow_digest == WORKFLOW_SHA256)
    verify_cost(source.decode())
    actor = api("user")
    # Attempt one is mandatory. A rerun could have a different triggering user.
    trusted(api(API), api(API + "/commits/main"), [actor, actor], sha)
    workflow = api(FLOW)
    require(workflow["path"] == WORKFLOW and workflow["state"] == "active")
    require(api(API + "/branches/main")["protected"] is True)
    return workflow["id"]


def pending(directory, day, manifest_digest):
    # Receipts and missing rows are trusted only under a separately reviewed pin.
    raw = (directory / "SHA256SUMS").read_bytes()
    require(hashlib.sha256(raw).hexdigest() == manifest_digest)
    hashes = {}
    for line in raw.decode().splitlines():
        checksum, name = line.split("  ", 1)
        require(name not in hashes)
        hashes[name] = checksum
    require(hashlib.sha256((directory / "coverage.csv").read_bytes()).hexdigest() == hashes["coverage.csv"])
    require({p.relative_to(directory).as_posix() for p in (directory / "rows").glob("*.json")}
            == {name for name in hashes if name.startswith("rows/")})
    if day == "2027-01-01":
        require(manifest_digest == JAN1_MANIFEST)
        subprocess.run(["git", "diff", "--quiet", "2c3d22cb0a8b0f02c2130f49e126adc78021cece",
                        "HEAD", "--", "audit.py", "constellation.py", "verification", "compat", "data"], check=True)
    revisions = (directory / "revisions.json").read_bytes()
    require(hashlib.sha256(revisions).hexdigest() == hashes["revisions.json"])
    with (directory / "coverage.csv").open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == len(ITEMS) and {r["repo"] for r in rows} == set(ITEMS))
    todo = []
    for r in rows:
        n, tip = r["repo"], r["tip"]
        stamp = dt.datetime.fromisoformat(r["observed_at"])
        require(stamp.tzinfo and stamp.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat() == day)
        local = directory / "rows" / (n.replace("/", "__") + ".json")
        if local.exists():
            raw = local.read_bytes()
            require(hashlib.sha256(raw).hexdigest() == hashes["rows/" + local.name])
            receipt = json.loads(raw)
            scanned = dt.datetime.fromisoformat(receipt["scanned_at"])
            require(scanned >= stamp and scanned.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat() == day)
            require(receipt["repo"] == n)
            if tip:
                require(receipt["pq"]["head_sha"] == receipt["constellation"]["head_sha"] == tip)
                require(all(receipt[k]["source_check"]["files"] > 0 for k in ("pq", "constellation")))
            else:
                require("HTTP 404" in receipt["pq_error"] and "not found" in receipt["constellation_error"])
            continue
        require(re.fullmatch("[a-f0-9]{40}", tip))
        todo.append([n, tip])
    return todo


def recover(request, lines, partial=False):
    """Only an explicit failed-run recovery can return a prefix without its trailer."""
    pins = batch(request)["pins"]
    chain = digest(request)
    rows = []
    finished = False
    for line in lines:
        if "SOLPQ1 " not in line:
            continue
        require(not finished and len(line) < 16000)
        raw = line.split("SOLPQ1 ", 1)[1].strip()
        token, record = json.loads(raw)
        require(encode([token, record]) == raw)
        if type(record) is int:
            require(token == chain and record == len(rows) == len(pins))
            finished = True
            continue
        i, at, data = record
        require(type(i) is int and i == len(rows) < len(pins))
        require(dt.datetime.fromisoformat(at).utcoffset() == dt.timedelta(0))
        chain = digest([chain, record])
        require(chain == token)
        rows.append(dict(repo=pins[i][0], pin=pins[i][1], scanned_at=at, source=validate(data)))
    require(finished or (partial and len(rows) < len(pins)))
    return rows


def projection(row):
    """Reconstruct only the inputs for the existing score and coverage guards."""
    import constellation
    from verification.check import KEYS
    from verification.runtime import score_fields

    name, pin = row["repo"], row["pin"]
    result = dict(repo=name, scanned_at=row["scanned_at"])
    for index, (check, facts, points) in zip(KEYS, validate(row["source"]), strict=True):
        con = index == "constellation"
        status = {0: "UNOBSERVED" if con else "FAIL", 10: "PARTIAL", 20: "PASS"}
        checks = {k: dict(status=status[v], points=v)
                  for k, v in zip(KEYS[index].split(), points, strict=True)}
        part = dict(repo=name, head_sha=pin, checks=checks, source_check=check,
                    files_scanned=check["files"], scanner_inputs=facts)
        if con:
            total = sum(points)
            grade = "BROAD" if total >= 80 else "MODERATE" if total >= 50 else "LIMITED" if total else "UNOBSERVED"
            part.update(score=total, grade=grade)
            if not facts and name not in constellation.SENDERS:
                part["no_client"] = True
        else:
            part.update(score_fields(name, checks, pin))
        result["constellation" if con else "pq"] = part
    return result


def verify_transition(sha, history):
    # Bind every byte of sequences 0..12, including the attempt-one checkpoint
    # authenticated by collect. Permit only the direct controller-only successor.
    require(digest(history) == JAN1_HISTORY)
    controller_transition(sha, JAN1_MAIN)


def controller_transition(sha, parent):
    require(subprocess.check_output(["git", "rev-parse", sha + "^1"], text=True).strip() == parent)
    changed = subprocess.check_output(
        ["git", "diff", "--no-renames", "--name-only", parent, sha], text=True)
    require(set(changed.splitlines()) == {"scripts/paired_control.py", "tests/test_paired_source.py"})


def remaining(directory, day, sha, manifest_digest, recovered=None, *, collecting=None, failed=None):
    # Only the direct successor of the deferred run may consume the sealed suffix.
    rollover = manifest_digest == JAN1_MANIFEST and sha != DEFER_MAIN
    require(collecting is None or rollover)
    todo = pending(directory, day, manifest_digest)
    seen = set()
    runs = set()
    paths = sorted(directory.glob(f"paired-{day}-*.request"))
    historical = directory / f"paired-{day}-{EMPTY_REQUEST}.request"
    if manifest_digest == JAN1_MANIFEST:
        # The only reviewed rollover. Do not allow a fresh ledger to reset
        # sequence zero. Dispatch still verifies the exact signed public head.
        require(day == "2027-01-01" and historical in paths)
        require(re.fullmatch("[0-9a-f]{40}", sha))
        if rollover:
            controller_transition(sha, DEFER_MAIN)
        subprocess.run(["git", "merge-base", "--is-ancestor", QUALIFIED_MAIN, sha], check=True)
        require(set(directory.glob(f"paired-{day}-*.checkpoint")) ==
                {path.with_suffix(".checkpoint") for path in paths if path != collecting})
    history = []
    entries = []
    for path in paths:
        raw = path.read_bytes()
        req = batch(json.loads(raw))
        entries.append((req["sequence"], path, raw, req))
    for sequence, path, raw, req in sorted(entries):
        require(req["day"] == day and path.name == f"paired-{day}-{digest(req)}.request")
        require(req["sequence"] not in seen)
        seen.add(req["sequence"])
        if path == collecting:
            require(sequence == 27 and req["main"] == sha and req["pins"] == todo == [PLUGIN]
                    and raw == encode(req).encode())
            continue
        # An unanswered dispatch is a stop, never an invitation to dispatch again.
        checkpoint = path.with_suffix(".checkpoint").read_bytes()
        result = json.loads(checkpoint)
        if manifest_digest == JAN1_MANIFEST:
            run = result["run"]
            require(type(run) is int and run > 0 and run not in runs)
            runs.add(run)
            require(raw == encode(req).encode() and checkpoint == encode(result).encode())
            history.append((sequence, digest(req), digest(result)))
            if rollover and sequence == 27:
                require(RETRY_CLAIM.read_text() == digest(req))
                require(req["pins"] == todo == [PLUGIN] and result["partial"] is False
                        and set(result) == {"run", "partial", "lines"} and len(result["lines"]) == 2)
            elif sequence > 12:
                require(todo[:1] == [PLUGIN] and req["pins"] == todo[1:1 + len(req["pins"])])
        if path == historical:
            require(manifest_digest == JAN1_MANIFEST and raw == encode(req).encode())
            require(checkpoint == encode(dict(run=EMPTY_RUN, partial=True, lines=[])).encode())
        elif manifest_digest == JAN1_MANIFEST and sequence <= 12:
            require(req["main"] == JAN1_MAIN and run != EMPTY_RUN)
            if sequence == 12:
                require(digest(req) == PLUGIN_REQUEST and digest(result) == PLUGIN_CHECKPOINT
                        and run == 53135179645 and result["partial"] is True
                        and len(result["lines"]) == 7 and req["pins"][7:] == [PLUGIN])
        else:
            require(req["main"] == (DEFER_MAIN if rollover and sequence < 27 else sha)
                    and result.get("run") != EMPTY_RUN)
        require(type(result["partial"]) is bool)
        rows = recover(req, result["lines"], result["partial"])
        if failed is not None and manifest_digest != JAN1_MANIFEST:
            for row in rows:
                failed.pop((row["repo"], row["pin"]), None)
            if result["partial"] and len(rows) < len(req["pins"]):
                key = tuple(req["pins"][len(rows)])
                failed[key] = failed.get(key, 0) + 1
        for row in rows:
            if rollover and sequence == 27:
                at = dt.datetime.fromisoformat(row["scanned_at"])
                require(at.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat() == day)
            todo.remove([row["repo"], row["pin"]])
            if recovered is not None:
                recovered.append(projection(row))
    require(seen == set(range(len(seen))))
    if manifest_digest == JAN1_MANIFEST:
        verify_transition(DEFER_MAIN, history[:13])
        if rollover:
            require(digest(history[:27]) == SEALED_HISTORY and history[26][2] == FINAL_CHECKPOINT)
            require(len(history) in (27, 28) and todo == ([PLUGIN] if len(history) == 27 else []))
            if collecting is not None:
                require(collecting in paths and len(history) == 27)
        else:
            require(todo[:1] == [PLUGIN])
    return todo


def reconcile(directory, day, sha, manifest_digest):
    """Read-only gate. Never install synthetic evidence or replace published rows."""
    import audit
    from scripts import scan_coverage as coverage
    from verification.check import average, verify_snapshot

    recovered = []
    require(not remaining(directory, day, sha, manifest_digest, recovered))
    receipts = coverage.read_receipts(directory / "rows") + recovered
    revisions = json.loads((directory / "revisions.json").read_bytes())
    totals = {k: json.loads((audit.DATA_DIR / (name + ".json")).read_bytes())["repos"]
              for k, name in coverage.SNAPSHOTS.items()}
    start = dt.datetime.fromisoformat(min(r["observed_at"] for r in revisions))
    receipts, revisions = coverage.validate(totals, receipts, revisions, (start, dt.datetime.now(dt.timezone.utc)))
    report = {}
    for key, index in coverage.SNAPSHOTS.items():
        fresh = [x[key] for x in receipts.values() if key in x]
        verify_snapshot(index, dict(repos=fresh, total_repos=len(fresh), avg_score=average(fresh)))
        report[key] = coverage.coverage(key, totals[key], receipts, revisions)
    print(encode(report))


def dispatch(directory, day, sha, manifest_digest, workflow_digest, free_on, size,
             *, retry_plugin=False, retry_failed=False):
    with (directory / ".paired-dispatch").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _dispatch(directory, day, sha, manifest_digest, workflow_digest, free_on, size,
                  retry_plugin=retry_plugin, retry_failed=retry_failed)


def _dispatch(directory, day, sha, manifest_digest, workflow_digest, free_on, size,
              *, retry_plugin=False, retry_failed=False):
    require(1 <= size <= LIMIT and not (retry_plugin and retry_failed))
    failed = {}
    todo = remaining(directory, day, sha, manifest_digest, failed=failed)
    if retry_plugin:
        require(day == free_on == "2027-01-01" and manifest_digest == JAN1_MANIFEST and size == 1
                and sha != DEFER_MAIN and todo == [PLUGIN])
    elif manifest_digest == JAN1_MANIFEST:
        require(not retry_failed)
        # Keep the unresolved pin in plan and reconcile, even at exhaustion.
        require(todo[:1] == [PLUGIN] and len(todo) > 1)
        todo = todo[1:]
    else:
        untried = [pair for pair in todo if tuple(pair) not in failed]
        if retry_failed:
            failed_todo = sorted((pair for pair in todo if tuple(pair) in failed),
                                 key=lambda pair: failed[tuple(pair)])
            require(size == 1 and not untried and failed_todo)
            todo = failed_todo
        else:
            # Never let one failing repository starve untried pins or loop on retries.
            require(untried)
            todo = untried
    sequence = len(list(directory.glob(f"paired-{day}-*.request")))
    req = batch(dict(day=day, main=sha, sequence=sequence, pins=todo[:size]))
    key = digest(req)
    path = directory / f"paired-{day}-{key}.request"
    workflow_id = preflight(sha, workflow_digest, free_on)
    if retry_plugin:
        require(sequence == 27 and workflow_id == 476519700)
    # Reject anything running or queued, including an older rescan in the shared group.
    for workflow in (FLOW, API + "/actions/workflows/rescan.yml"):
        runs = api(workflow + "/runs?per_page=100")
        if retry_plugin and workflow == FLOW:
            # Even a stale copy of the pre-retry directory cannot authorize a second POST.
            verify_runs(directory, runs)
        require(all(r["status"] == "completed" and r["display_title"] != "paired-" + key
                    for r in runs["workflow_runs"]))
    if retry_plugin:
        # Never release the claim, even on a crash or an ambiguous POST.
        with RETRY_CLAIM.open("x") as claim:
            claim.write(key)
            claim.flush()
            os.fsync(claim.fileno())
        parent_fd = os.open(RETRY_CLAIM.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    with path.open("x") as f:
        f.write(encode(req))
    print(path, flush=True)
    api(FLOW + "/dispatches", {"ref": "main", "inputs": {
        "main": sha, "batch": encode(req), "batch_id": key}})


def verify_runs(directory, runs, extra=None):
    expected = {json.loads(p.read_bytes())["run"] for p in directory.glob("paired-2027-01-01-*.checkpoint")}
    require(len(expected) == 27)
    if extra is not None:
        require(extra not in expected)
        expected.add(extra)
    records = runs["workflow_runs"]
    require(runs["total_count"] == len(records) == len(expected)
            and {r["id"] for r in records} == expected
            and all(r["run_attempt"] == 1 and r["status"] == "completed" for r in records))


def collect(path, run_id):
    req = batch(json.loads(path.read_bytes()))
    retry = req["day"] == "2027-01-01" and req["sequence"] >= 27
    if retry:
        require(RETRY_CLAIM.read_text() == digest(req))
        remaining(path.parent, req["day"], req["main"], JAN1_MANIFEST, collecting=path)
        listing = api(FLOW + "/runs?per_page=100")
        verify_runs(path.parent, listing, run_id)
        require([r["id"] for r in listing["workflow_runs"]
                 if r["display_title"] == "paired-" + digest(req)] == [run_id])
    run = api(API + f"/actions/runs/{run_id}")
    trusted(api(API), api(API + "/commits/" + req["main"]),
            [run["actor"], run["triggering_actor"]], req["main"])
    require(run["id"] == run_id and run["event"] == "workflow_dispatch"
            and run["path"] == WORKFLOW and run["run_attempt"] == 1
            and run["head_branch"] == "main" and run["head_sha"] == req["main"]
            and run["display_title"] == "paired-" + digest(req)
            and run["status"] == "completed" and run["conclusion"] in ("success", "failure", "timed_out"))
    partial = run["conclusion"] != "success"
    if retry:
        require(not partial and run["workflow_id"] == 476519700)
    log = subprocess.check_output(["gh", "run", "view", str(run_id), "-R", REPO, "--log"],
                                  timeout=90, text=True)
    lines = [line.split("SOLPQ1 ", 1)[1] for line in log.splitlines() if "SOLPQ1 " in line]
    lines = ["SOLPQ1 " + line for line in lines]
    if retry:
        require(len(lines) == 2)
    rows = recover(req, lines, partial)
    require(path.stem == f"paired-{req['day']}-{digest(req)}")
    for row in rows:
        at = dt.datetime.fromisoformat(row["scanned_at"])
        if retry:
            require(at.astimezone(ZoneInfo("Europe/Berlin")).date().isoformat() == req["day"])
        require(dt.datetime.fromisoformat(run["run_started_at"]) <= at <= dt.datetime.fromisoformat(run["updated_at"]))
    with path.with_suffix(".checkpoint").open("x") as f:
        f.write(encode(dict(run=run_id, partial=partial, lines=lines)))
    if partial:
        diagnostic = extract_diagnostic(log)
        if diagnostic:
            print(diagnostic, file=sys.stderr)
    print(len(rows), "observations, publication review required")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    for action in ("plan", "dispatch", "reconcile"):
        cmd = commands.add_parser(action)
        cmd.add_argument("directory", type=Path)
        cmd.add_argument("day")
        cmd.add_argument("sha")
        cmd.add_argument("manifest_digest")
        if action == "dispatch":
            cmd.add_argument("workflow_digest")
            cmd.add_argument("--free-on", required=True)
            cmd.add_argument("--retry-plugin", action="store_true")
            cmd.add_argument("--retry-failed", action="store_true")
            cmd.add_argument("--size", type=int, default=1)
    cmd = commands.add_parser("collect")
    cmd.add_argument("path", type=Path)
    cmd.add_argument("run_id", type=int)
    args = vars(parser.parse_args())
    action = args.pop("command")
    if action == "plan":
        print(encode(remaining(**args)))
    elif action == "reconcile":
        reconcile(**args)
    elif action == "collect":
        collect(**args)
    else:
        dispatch(**args)
