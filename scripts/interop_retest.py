#!/usr/bin/env python3
"""Check release metadata and retest exact published SDK versions against local V2 wires."""

import argparse
import json
import os
import re
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ROOT / "data" / "interop-retest-targets.json"
VERSION = re.compile(
    r"[0-9]+[.][0-9]+[.][0-9]+(?:-[a-zA-Z0-9-]+(?:[.][a-zA-Z0-9-]+)*)?"
)
# Only these registry aliases are part of the retest policy. Registry tags are
# untrusted metadata, so arbitrary publisher-defined tags never select code.
CHANNEL_TAGS = {
    "pq": ("pq", "post-quantum", "quantum"),
    "experimental": ("experimental", "next", "canary", "beta", "alpha"),
}
RESOLVED = ROOT / "data" / "resolved-dependencies.json"
REVIEWED = ROOT / "data" / "reviewed-retests.json"
RESULTS = ROOT / "compat" / "results.json"
SCOREBOARD = ROOT / "data" / "scoreboard.json"


def fixture_contract():
    """Return the immutable set of fixture ids and formats a probe must report."""
    wires = json.loads((ROOT / "compat" / "wires.json").read_text())
    return {wire["transaction"]: wire["format"] for wire in wires}


def load_targets():
    data = json.loads(TARGETS.read_text())
    if data.get("schema_version") != 1:
        raise ValueError("unsupported target schema")
    expected = sorted(fixture_contract())
    reviewed = json.loads(RESULTS.read_text())["tests"]
    for target in data["targets"]:
        for version in (target["baseline"], target["preview"]):
            observed = sorted(
                row["transaction"]
                for row in reviewed
                if row["sdk"] == target["package"] and row["version"] == version
            )
            if not expected or observed != expected:
                raise ValueError(
                    f"Missing or duplicate reference results for {target['package']} {version}"
                )
    return data["targets"]


def release(target, fetch=urlopen):
    request = Request(
        "https://api.github.com/repos/{}/releases/latest".format(target["repository"]),
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "solpq-interop-retest",
        },
    )
    with fetch(request, timeout=20) as response:
        data = json.load(response)
    return {
        "tag": data["tag_name"],
        "published_at": data.get("published_at"),
        "url": data["html_url"],
    }


def npm_latest(target, runner=subprocess.run):
    """Return the registry's current stable alias without executing package code."""
    channels = npm_channels(target, runner)
    return next(row["version"] for row in channels if row["channel"] == "stable")


def npm_channels(target, runner=subprocess.run):
    """Resolve reviewed release aliases to exact versions without running package code."""
    with tempfile.TemporaryDirectory(prefix="solpq-npm-") as work:
        clean_env = minimal_env(Path(work))
        done = runner(
            ["npm", "view", target["package"], "dist-tags", "--json"],
            cwd=work,
            text=True,
            capture_output=True,
            env=clean_env,
            timeout=60,
        )
    if done.returncode:
        raise ValueError(
            "could not resolve npm version for {}: {}".format(
                target["package"], done.stderr[-200:].strip()
            )
        )
    tags = json.loads(done.stdout)
    stable = tags.get("latest") if isinstance(tags, dict) else None
    if not isinstance(stable, str) or not VERSION.fullmatch(stable) or "-" in stable:
        raise ValueError("npm returned no stable version for {}".format(target["package"]))
    channels = [{"channel": "stable", "tag": "latest", "version": stable}]
    for channel, names in CHANNEL_TAGS.items():
        for tag in names:
            version = tags.get(tag)
            if isinstance(version, str) and VERSION.fullmatch(version):
                row = {"channel": channel, "tag": tag, "version": version}
                if row not in channels:
                    channels.append(row)
    return channels


def channel_versions(target, channels):
    """Return release roles grouped by exact version in retest priority order."""
    stable = next(row["version"] for row in channels if row["channel"] == "stable")
    pq = [row for row in channels if row["channel"] == "pq"]
    experimental = [row for row in channels if row["channel"] == "experimental"]
    ordered = [
        {"channel": "stable", "tag": "latest", "version": stable},
        *pq,
        {"channel": "experimental", "tag": "pinned-preview", "version": target["preview"]},
        {"channel": "baseline", "tag": "pinned-baseline", "version": target["baseline"]},
        *experimental,
    ]
    result = {}
    for row in ordered:
        if not VERSION.fullmatch(row["version"]):
            raise ValueError("release channel did not resolve an exact version")
        result.setdefault(row["version"], []).append(
            {"channel": row["channel"], "tag": row["tag"]}
        )
    return result


def minimal_env(work):
    """Environment allowed to reach a published package process."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(work),
        "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
        "LANG": "C.UTF-8",
        "CI": "true",
        "npm_config_cache": str(Path(work) / ".npm"),
    }


def affected_records(target):
    """Return package-family context. This is not a version-exact application lead."""
    if not RESOLVED.exists():
        return []
    records = json.loads(RESOLVED.read_text()).get("records", [])
    packages = {target["package"]}
    if target["package"] == "@solana/kit":
        packages.add("@solana/transactions")
    return [record["repo"] for record in records if record.get("package") in packages]


def current_locks(target):
    """Return current lockfile leads for a target SDK.

    Matching evidence identifies a project that merits an application retest.
    It does not transfer a library verdict to the application. The score row
    and dependency evidence must agree on repository, commit, package, and
    reviewed library version. A lockfile may contain several versions, so a
    match records that ambiguity rather than selecting one for the application.
    """
    if not RESOLVED.exists() or not SCOREBOARD.exists():
        return []
    scoreboard = json.loads(SCOREBOARD.read_text()).get("repos", [])
    indexed = {row.get("repo"): row for row in scoreboard}
    records = json.loads(RESOLVED.read_text()).get("records", [])
    leads = []
    for record in records:
        repo = record.get("repo")
        row = indexed.get(repo)
        test = row.get("library_test", {}) if isinstance(row, dict) else {}
        if (
            not isinstance(row, dict)
            or not isinstance(test, dict)
            or row.get("runtime_status") != "UNTESTED"
            or test.get("passed") != 0
            or test.get("fixtures", 0) < 4
            or row.get("head_sha") != record.get("commit")
            or test.get("package") != target["package"]
            or record.get("package") != target["package"]
            or test.get("version") != record.get("tested_version")
            or record.get("status") not in ("single", "multiple")
            or not isinstance(record.get("versions"), list)
        ):
            continue
        leads.append(
            {
                "repo": repo,
                "commit": record["commit"],
                "lockfile": record["path"],
                "status": record["status"],
                "versions": record["versions"],
                "tested_version": record["tested_version"],
            }
        )
    return sorted(leads, key=lambda lead: lead["repo"].lower())


def exact_retest_leads(target, version):
    return [lead for lead in current_locks(target) if version in lead["versions"]]


def locked_versions(target):
    """Match the exact versions in the website queue, once per SDK build."""
    return sorted({
        version
        for lead in current_locks(target)
        for version in lead["versions"]
        if isinstance(version, str) and VERSION.fullmatch(version)
    })


# Both versions import dist/lib/client, missing in newer 7.x releases.
INSTALL_PINS = {
    ("@solana/web3.js", version): "rpc-websockets@7.5.1"
    for version in ("1.77.4", "1.87.6")
}


def run_probe(target, version, runner=subprocess.run):
    adapter = {"@solana/kit": "kit.mjs", "@solana/web3.js": "web3.mjs"}[
        target["package"]
    ]
    if not VERSION.fullmatch(version):
        raise ValueError("expected an exact npm version")
    with tempfile.TemporaryDirectory(prefix="solpq-interop-") as temp:
        work = Path(temp)
        package = ROOT / "compat" / "interop" / "package.json"
        (work / "package.json").write_text(package.read_text())
        (work / "reader.mjs").write_text((package.parent / adapter).read_text())
        # ESM resolves a bare package from the probe's own location. Copy the
        # tiny reviewed adapter beside the isolated node_modules directory.
        (work / "probe.mjs").write_text(
            (ROOT / "compat" / "interop" / "probe.mjs").read_text()
        )
        (work / "wires.json").write_text((ROOT / "compat" / "wires.json").read_text())
        clean_env = minimal_env(work)
        pin = INSTALL_PINS.get((target["package"], version))
        try:
            install = runner(
                [
                    "npm",
                    "install",
                    "--ignore-scripts",
                    "--no-audit",
                    "--no-fund",
                    "--package-lock=false",
                    "{}@{}".format(target["package"], version),
                    *([pin] if pin else []),
                ],
                cwd=work,
                text=True,
                capture_output=True,
                env=clean_env,
                timeout=120,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return incomplete_run(target, version, f"install unavailable: {error}")
        if install.returncode:
            return incomplete_run(
                target,
                version,
                "install failed: " + install.stderr[-300:].strip(),
            )
        try:
            done = runner(
                ["node", "probe.mjs", target["package"], version],
                cwd=work,
                text=True,
                capture_output=True,
                env=clean_env,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            return incomplete_run(target, version, f"probe unavailable: {error}")
        if done.returncode:
            # The tail of a Node stack often contains only frames and a version.
            reason = next(
                (line for line in done.stderr.splitlines() if re.match(r"^\w*Error(?: \[.*?\])?:", line)),
                done.stderr.strip(),
            )
            return incomplete_run(target, version, "probe failed: " + reason[:300])
        try:
            run = json.loads(done.stdout)
        except (json.JSONDecodeError, TypeError) as error:
            return incomplete_run(target, version, f"invalid probe JSON: {error}")
        return validate_run(target, version, run)


def incomplete_run(target, version, diagnostic):
    return {
        "package": target["package"],
        "version": version,
        "fixtures": 0,
        "passed": 0,
        "outcomes": [],
        "failures": [{"error": diagnostic}],
        "complete": False,
        "diagnostics": [diagnostic],
    }


def outcome_errors(outcomes, expected):
    """Apply the same fixture contract to saved reviews and fresh probe output."""
    diagnostics = []
    ids = [row.get("transaction") for row in outcomes if isinstance(row, dict)]
    if not all(isinstance(item, str) for item in ids):
        return ["invalid transaction identifier"]
    if (
        len(ids) != len(outcomes)
        or len(set(ids)) != len(ids)
        or set(ids) != set(expected)
    ):
        diagnostics.append("probe outcomes do not cover every saved wire exactly once")
    for row in outcomes:
        if not isinstance(row, dict) or row.get("format") != expected.get(
            row.get("transaction")
        ):
            diagnostics.append("probe outcome format differs from the saved wire")
            break
        if row.get("result") not in ("passed", "failed"):
            diagnostics.append("probe outcome has an invalid result")
            break
    return diagnostics


def reviewed_index():
    """An empty pass set still represents a complete review."""
    rows = json.loads(REVIEWED.read_text())
    if not isinstance(rows, list):
        raise ValueError("expected an array of reviewed SDK builds")
    expected = fixture_contract()
    index = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid reviewed SDK build")
        sdk, version = row.get("sdk"), row.get("version")
        if not isinstance(sdk, str) or not isinstance(version, str) or not VERSION.fullmatch(version):
            raise ValueError("invalid reviewed SDK identity")
        key = (sdk, version)
        if key in index:
            raise ValueError(f"duplicate reviewed build {sdk}@{version}")
        outcomes = row.get("outcomes")
        if not isinstance(outcomes, list) or outcome_errors(outcomes, expected):
            raise ValueError(f"invalid reviewed fixtures for {sdk}@{version}")
        index[key] = {o["transaction"] for o in outcomes if o["result"] == "passed"}
    return index


def unreviewed_versions(target):
    reviewed = reviewed_index()
    versions = {
        v
        for v in locked_versions(target)
        if (target["package"], v) not in reviewed
    }
    # A version only becomes a downstream lead through a current exact lock.
    # Retest the most widely used, unambiguous locks before archival versions.
    def priority(version):
        leads = exact_retest_leads(target, version)
        return (-len(leads), -sum(lead["status"] == "single" for lead in leads), version)

    return sorted(versions, key=priority)


def validate_run(target, version, run):
    """Reject partial or substituted probe output before using it as evidence."""
    expected = fixture_contract()
    diagnostics = []
    if not isinstance(run, dict):
        return incomplete_run(target, version, "probe result is not an object")
    if run.get("package") != target["package"]:
        diagnostics.append("probe reported a different package")
    if run.get("version") != version:
        diagnostics.append("probe reported a different version")
    if run.get("installPin") != INSTALL_PINS.get((target["package"], version)):
        diagnostics.append("probe reported a different dependency pin")
    outcomes = run.get("outcomes")
    if not isinstance(outcomes, list):
        diagnostics.append("probe did not report outcomes")
        outcomes = []
    diagnostics.extend(outcome_errors(outcomes, expected))
    passed = sum(
        row.get("result") == "passed" for row in outcomes if isinstance(row, dict)
    )
    controls = sum(
        row.get("result") == "passed" and row.get("format") != "v2"
        for row in outcomes
        if isinstance(row, dict)
    )
    v2 = sum(
        row.get("result") == "passed" and row.get("format") == "v2"
        for row in outcomes
        if isinstance(row, dict)
    )
    for key, actual in (
        ("fixtures", len(expected)),
        ("passed", passed),
        ("controls_passed", controls),
        ("v2_passed", v2),
    ):
        if type(run.get(key)) is not int or run.get(key) != actual:
            diagnostics.append(f"probe {key} total does not match outcomes")
    if diagnostics:
        return incomplete_run(target, version, "; ".join(diagnostics))
    return {**run, "complete": True, "diagnostics": []}


def passed_fixtures(run):
    if not run.get("complete"):
        return set()
    return {
        row["transaction"]
        for row in run.get("outcomes", [])
        if row["result"] == "passed"
    }


def expected_passes(target, channel="preview"):
    """Use the committed probe outputs as the expected pinned fixture contract."""
    results = json.loads(RESULTS.read_text())
    return {
        row["transaction"]
        for row in results.get("tests", [])
        if row.get("sdk") == target["package"]
        and row.get("version") == target[channel]
        and row.get("result") == "ok"
    }


def reviewed_passes(target, version):
    """Preserve a committed positive result for the exact release under test."""
    results = json.loads(RESULTS.read_text())
    return {
        row["transaction"]
        for row in results.get("tests", [])
        if row.get("sdk") == target["package"]
        and row.get("version") == version
        and row.get("result") == "ok"
    }


def result(target, versions, fetch=urlopen, runner=subprocess.run, release_info=None):
    latest = release_info or release(target, fetch)
    latest_version = latest.get("npm_version") or latest.get("tag", "").removeprefix(
        "v"
    )
    if not latest_version:
        raise ValueError("release metadata does not contain a package version")
    channels = latest.get("channels", [])
    by_version = (
        channel_versions(target, channels)
        if channels
        else {
            latest_version: [{"channel": "stable", "tag": "latest"}],
            target["preview"]: [{"channel": "experimental", "tag": "pinned-preview"}],
            target["baseline"]: [{"channel": "baseline", "tag": "pinned-baseline"}],
        }
    )
    # P0 release channels are first. Explicit lockfile selection remains
    # available for adoption evidence and cannot displace the current channels.
    requested = list(dict.fromkeys([*by_version, *versions]))
    reviews = reviewed_index()
    formats = fixture_contract()
    runs = [run_probe(target, version, runner) for version in requested]
    for run in runs:
        run["exact_retest_leads"] = exact_retest_leads(target, run["version"])
        run["channels"] = by_version.get(
            run["version"], [{"channel": "locked", "tag": "exact"}]
        )
    baseline = next(run for run in runs if run["version"] == target["baseline"])
    incomplete = [run["version"] for run in runs if not run.get("complete", False)]
    regressions = []
    for run in runs:
        version = run["version"]
        if version in incomplete:
            continue
        prior = reviewed_passes(target, version) | reviews.get(
            (target["package"], version), set()
        )
        labels = {row["channel"] for row in by_version.get(version, [])}
        # A canary, next, alpha or beta tag alone makes no PQ support claim.
        # Always protect the exact build's previously reviewed passes.
        preview_tag = any(row["tag"] == "experimental" for row in by_version.get(version, []))
        if version == target["preview"] or (
            "stable" not in labels and ("pq" in labels or preview_tag)
        ):
            expected = expected_passes(target) | prior
            comparison = "pq" if "pq" in labels else "experimental"
        else:
            expected = (
                expected_passes(target, "baseline")
                | prior
                | passed_fixtures(baseline)
            )
            comparison = (
                "stable"
                if "stable" in labels or "baseline" in labels
                else "pq"
                if "pq" in labels
                else "experimental"
                if "experimental" in labels
                else "locked"
                if version in versions
                else "requested"
            )
        for transaction in sorted(expected - passed_fixtures(run)):
            loss = transaction in prior
            regressions.append(
                {
                    "kind": "reviewed_loss" if loss else "reference_gap",
                    "version": version,
                    "format": formats[transaction],
                    "comparison": comparison,
                    "transaction": transaction,
                    "message": (
                        f"{version} lost a previously recorded pass"
                        if loss else f"{version} missed a reference pass"
                    ),
                }
            )
    return {
        "package": target["package"],
        "repository": target["repository"],
        "release": latest,
        "latest_version": latest_version,
        "affected_repositories": affected_records(target),
        "incomplete": incomplete,
        "regression": bool(regressions),
        "regressions": regressions,
        "runs": runs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", action="append", default=[])
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--version", action="append", default=[])
    selection.add_argument("--locked", action="store_true", help="Include every exact version in current application lockfiles")
    selection.add_argument(
        "--unreviewed", action="store_true",
        help="Include exact lockfile versions missing from reviewed retests",
    )
    parser.add_argument("--metadata-only", action="store_true")

    parser.add_argument("--fail-on-regression", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    targets = [
        t for t in load_targets() if not args.package or t["package"] in args.package
    ]
    if args.locked or args.unreviewed:
        if args.metadata_only:
            parser.error("lockfile selection requires a replay")
        if not RESOLVED.exists() or not SCOREBOARD.exists():
            parser.error("lockfile selection requires dependency evidence and the scoreboard")
    if any(not VERSION.fullmatch(v) for v in args.version):
        parser.error("supply an exact npm version")
    if args.version and len(targets) != 1:
        parser.error("select one --package with --version")
    if not targets or set(args.package) - {t["package"] for t in targets}:
        parser.error("no matching target package")
    report = {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "advisory": True,
        "runs": [],
    }
    for target in targets:
        versions = args.version
        if args.unreviewed:
            versions = unreviewed_versions(target)
        elif args.locked:
            versions = locked_versions(target)
        try:
            latest = release(target)
        except (OSError, ValueError, KeyError):
            latest = {"warning": "GitHub release metadata unavailable"}
        try:
            latest["channels"] = npm_channels(target)
            latest["npm_version"] = next(
                row["version"]
                for row in latest["channels"]
                if row["channel"] == "stable"
            )
        except (OSError, ValueError, subprocess.TimeoutExpired) as error:
            report["runs"].append(
                {
                    "package": target["package"],
                    "release": latest,
                    **({"unreviewed_versions": versions} if args.unreviewed else {}),
                    "incomplete": ["npm latest"],
                    "error": str(error),
                    "runs": [],
                }
            )
            continue
        if args.metadata_only:
            report["runs"].append(
                {
                    "package": target["package"],
                    "repository": target["repository"],
                    "release": latest,
                    "affected_repositories": affected_records(target),
                }
            )
        else:
            report["runs"].append(result(target, versions, release_info=latest))
        if args.unreviewed:
            report["runs"][-1]["unreviewed_versions"] = versions
    encoded = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded)
    else:
        print(encoded, end="")
    if any(row.get("incomplete") for row in report["runs"]):
        raise SystemExit("incomplete interop run, see failures in the report")
    if args.fail_on_regression and any(row.get("regression") for row in report["runs"]):
        raise SystemExit("interop regression against pinned references")


if __name__ == "__main__":
    main()
