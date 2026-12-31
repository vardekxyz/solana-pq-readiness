"""Inventory public Git refs and inspect immutable objects without checking out upstream code."""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
# Git blob IDs of the exact bytes at https://repo.yarnpkg.com/<version>/packages/yarnpkg-cli/bin/yarn.js.
# Unknown versions and changes to a vendored executable stay eligible for inspection.
YARN_DISTRIBUTIONS = {
    "yarn-3.2.0.cjs": "59267757f98a302a96d4ff8f5ccd3e48916a930a",
    "yarn-3.2.2.cjs": "0912bea85eae19181704c80a91b74e74224adee8",
    "yarn-3.3.1.cjs": "53a282e439a38c102336ebd39720d3418f3d8160",
    "yarn-3.5.0.cjs": "093e64a9fe4694d9efd5f7a332843ab417969760",
    "yarn-3.6.0.cjs": "a688ef2fd755102ea03d2b23aba7705fd1f3a25d",
    "yarn-3.6.4.cjs": "ebd9272da5e063e8b094b792a1fd457769dfdac8",
    "yarn-4.0.1.cjs": "2fd4d1d1d1d7f08a06d4ab4699131b76687dea51",
    "yarn-4.0.2.cjs": "f12c120ed1392adb0b6ba8e48a276fb91f502b18",
    "yarn-4.1.0.cjs": "738adce5914a0e193f2e1255e4dcf7042256a1c1",
    "yarn-4.1.1.cjs": "233bb7a3b2b6ff6f15ad44618c5581fa166c9dd0",
    "yarn-4.10.3.cjs": "b4f42cedff2c9fff925f48f94c0a3f54ce73974d",
    "yarn-4.12.0.cjs": "f979d768e2b3a4259fec159a9d2fd0aeb370a22d",
    "yarn-4.13.0.cjs": "dc3067ee3b9e1def4ac66c981b6688063ef0ce48",
    "yarn-4.14.1.cjs": "7c010f0bdb8cbec404043bd719f2c1ee7d6934f3",
    "yarn-4.18.0.cjs": "57ec26f4e2d6731486039d80c41af9f8c8757cfc",
    "yarn-4.18.1.cjs": "5c462ff4d5532da5eb6ba0b3c8984516d4600d22",
    "yarn-4.2.2.cjs": "ea34d01a49a21b554e5b1318b15920f91a17caf7",
    "yarn-4.3.1.cjs": "270158ae3b8877007acd26352eee76a381955f46",
    "yarn-4.4.0.cjs": "a735b8acc3412928530bf7ba2b3aa479adb61b7d",
    "yarn-4.5.1.cjs": "2a9a92037e8575ba904755d9207d4b09628478d6",
    "yarn-4.5.3.cjs": "7529af2ee2a7714040c97503de543d6912b33d06",
    "yarn-4.6.0.cjs": "fe63e51e6b231ccc13ac85a60bb6cc78e06d1529",
}
ENV = dict(
    os.environ,
    GIT_CONFIG_GLOBAL=os.devnull,
    GIT_CONFIG_SYSTEM=os.devnull,
    GIT_TERMINAL_PROMPT="0",
    GIT_NO_LAZY_FETCH="1",
)
SOURCE = (
    ".rs",
    ".go",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".cs",
    ".kt",
    ".java",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".jsx",
    ".swift",
    ".dart",
    ".rb",
)
MANIFEST = {
    "cargo.toml",
    "package.json",
    "go.mod",
    "pyproject.toml",
    "requirements.txt",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "package.swift",
    "pubspec.yaml",
}
IGNORE = {
    "node_modules",
    "vendor",
    "target",
    "dist",
    "build",
    "third_party",
    "coverage",
    ".git",
}
PATTERNS = {
    "pq": rb"ml[-_ ]?dsa(?:[-_ ]?44)?|post[-_ ]?quantum|dilithium|pq[-_ ]?(?:signature|transaction|signer)",
    "v2": rb"(?:tx|transaction|message)[-_ ]?v2\b|\bv2[-_ ]?(?:transaction|message)|typed[-_ ]?signers?",
    "expanded": rb"(?:packet|transaction|tx[_ ]?size|wire)[^\n]{0,80}(?:8_?192|12_?288|(?:8|12)[ _-]?kib)",
    "legacy_size": rb"(?:packet|transaction|tx[_ ]?size|wire)[^\n]{0,80}1_?232\b",
    "sdk": rb"@solana/(?:kit|web3\.js|transactions)|solana[-_]sdk|solana[-_]transaction|solana-go|solders",
}
# Cheap literal filters avoid five full regex passes over unrelated files.
PREFIXES = {
    "pq": (b"ml", b"post", b"dilithium", b"pq"),
    "v2": (b"v2", b"signer"),
    "expanded": (b"192", b"288", b"kib"),
    "legacy_size": (b"232",),
    "sdk": (b"solana", b"solders"),
}
RULES = {k: re.compile(v) for k, v in PATTERNS.items()}


def now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def url(repo):
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo) or set(repo.split("/")) & {".", ".."}:
        raise ValueError("invalid slug")
    return f"https://github.com/{repo}.git"


def discover(repo):
    # The Git advertisement returns the complete requested namespace, without REST page limits.
    output = subprocess.check_output(
        ["git", "ls-remote", "--symref", url(repo), "HEAD", "refs/heads/*"],
        timeout=60,
        env=ENV,
        stderr=subprocess.PIPE,
        text=True,
    )
    refs = {}
    default = None
    for line in output.splitlines():
        value, ref = line.split("\t")
        if ref == "HEAD" and value.startswith("ref: refs/heads/"):
            default = value[16:]
        if ref.startswith("refs/heads/"):
            if not re.fullmatch("[0-9a-f]{40}", value):
                raise ValueError("invalid object")
            refs[ref[11:]] = value
    return {"repo": repo, "time": now(), "refs": refs, "default": default}


@dataclass
class Recovery:
    remaining: int = 2 * 2**30
    batches: int = 40


def fetch(directory, repo, heads, seconds, *, objects=False):
    if seconds <= 0 or shutil.disk_usage(directory).free < 5 * 2**30:
        raise TimeoutError("fetch budget")
    if not objects:
        subprocess.run(["git", "init", "--bare", "-q", directory], env=ENV, check=True)
    cmd = [
        "git",
        "-c",
        "fetch.unpackLimit=1",
        "-c",
        "index.threads=1",
        "fetch",
        "--quiet",
        "--no-tags",
        "--no-auto-maintenance",
        *(
            ["--no-write-fetch-head"]
            if objects
            else ["--depth=1", "--filter=blob:limit=2m"]
        ),
        url(repo),
        "--stdin",
    ]
    with tempfile.TemporaryFile() as requests:
        requests.write("".join(h + "\n" for h in sorted(heads)).encode())
        requests.seek(0)
        with subprocess.Popen(
            cmd,
            cwd=directory,
            env=ENV,
            stdin=requests,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            end = time.monotonic() + seconds
            while proc.poll() is None:
                if (
                    time.monotonic() >= end
                    or shutil.disk_usage(directory).free < 5 * 2**30
                ):
                    os.killpg(proc.pid, signal.SIGKILL)
                    raise TimeoutError("fetch budget")
                time.sleep(0.25)
            if proc.returncode:
                raise subprocess.CalledProcessError(
                    proc.returncode, "fetch", stderr=proc.stderr.read()
                )


def inspect(directory, heads, end, blobs=None, deferred=None):
    trees = {}
    if blobs is None:
        blobs = {}
    with subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=directory,
        env=ENV,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:

        def read(oid, kind):
            proc.stdin.write(oid.encode() + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if len(header) == 2 and header[1] == b"missing":
                return None
            if len(header) != 3 or header[1] != kind:
                raise ValueError("unexpected object")
            data = proc.stdout.read(int(header[2]))
            if proc.stdout.read(1) != b"\n":
                raise ValueError("incomplete object")
            return data

        def tree(oid, scope=""):
            # A subtree can also appear outside .yarn/releases in the same commit.
            cache_key = (oid, scope)
            if cache_key in trees:
                return trees[cache_key]
            if time.monotonic() > end:
                raise TimeoutError("scan budget")
            data = read(oid, b"tree")
            if data is None:
                raise ValueError("missing tree")
            counts, hits, omitted, tooling = [0, 0], {}, [], []
            pos = 0
            while pos < len(data):
                split = data.index(b"\0", pos)
                mode, raw = data[pos:split].split(b" ", 1)
                name = raw.decode(errors="surrogateescape")
                key = data[split + 1 : split + 21].hex()
                pos = split + 21
                lower = name.lower()
                if mode == b"40000" and lower not in IGNORE:
                    child = ""
                    if name == ".yarn":
                        child = ".yarn"
                    elif scope == ".yarn" and name == "releases":
                        child = ".yarn/releases"
                    sub, evidence, missing, excluded = tree(key, child)
                    tooling.extend(name + "/" + path for path in excluded)
                    for i in range(2):
                        counts[i] += sub[i]
                    for label, (path, line) in evidence.items():
                        hits.setdefault(label, (name + "/" + path, line))
                    omitted.extend(name + "/" + path for path in missing)
                elif mode in (b"100644", b"100755"):
                    if (
                        scope == ".yarn/releases"
                        and YARN_DISTRIBUTIONS.get(name) == key
                    ):
                        tooling.append(name)
                        continue
                    manifest = lower in MANIFEST or lower.endswith(".csproj")
                    if not manifest and not lower.endswith(SOURCE):
                        continue
                    if key not in blobs:
                        content = read(key, b"blob")
                        if content is None and deferred is not None:
                            deferred.add(key)
                        if (
                            content is None
                            or b"\x00" in content
                            or content.startswith(
                                b"version https://git-lfs.github.com/spec/"
                            )
                        ):
                            blobs[key] = None
                        else:
                            folded = content.lower()
                            blobs[key] = {
                                label: content.count(b"\n", 0, m.start()) + 1
                                for label, rule in RULES.items()
                                if any(p in folded for p in PREFIXES[label])
                                and (m := rule.search(folded))
                            }
                    if blobs[key] is None:
                        omitted.append(name)
                        continue
                    counts[int(manifest)] += 1
                    for label, line in blobs[key].items():
                        if manifest or label != "sdk":
                            hits.setdefault(
                                ("manifest." if manifest else "source.") + label,
                                (name, line),
                            )
            trees[cache_key] = counts, hits, omitted, tooling
            return trees[cache_key]

        try:
            for head in sorted(heads):
                commit = read(head, b"commit")
                if not commit:
                    continue
                counts, hits, missing, tooling = tree(
                    commit.splitlines()[0].split()[1].decode()
                )
                yield (
                    head,
                    {
                        "source": counts[0],
                        "manifests": counts[1],
                        "hits": hits,
                        "missing": missing,
                        "excluded_yarn_tools": tooling,
                        "checked_at": now(),
                    },
                )
        finally:
            proc.stdin.close()


def recover(directory, repo, deferred, end, budget):
    # Request only missing source/manifest objects. Explicit wants are optional on Git servers.
    if (
        not deferred
        or not budget.batches
        or not budget.remaining
        or time.monotonic() + 15 >= end
    ):
        return set()
    budget.batches -= 1
    batch = sorted(deferred)[:64]
    fetch(directory, repo, batch, min(90, end - time.monotonic() - 10), objects=True)
    metadata = subprocess.check_output(
        ["git", "cat-file", "--batch-check"],
        cwd=directory,
        env=ENV,
        input="".join(oid + "\n" for oid in batch).encode(),
        timeout=10,
    )
    accepted = set()
    remaining = min(512 * 2**20, budget.remaining)
    for line in metadata.splitlines():
        fields = line.split()
        if len(fields) != 3 or fields[1] != b"blob":
            continue
        oid, size = fields[0].decode(), int(fields[2])
        if oid in deferred and size <= min(64 * 2**20, remaining):
            remaining -= size
            budget.remaining -= size
            accepted.add(oid)
    return accepted


def scan(repo, heads, end, budget=None):
    with tempfile.TemporaryDirectory() as directory:
        fetch(directory, repo, heads, min(240, end - time.monotonic()))
        blobs, deferred, incomplete = {}, set(), set()
        for sha, record in inspect(directory, heads, end, blobs, deferred):
            if record["missing"]:
                incomplete.add(sha)
            yield sha, record
        accepted = recover(directory, repo, deferred, end, budget or Recovery())
        if accepted:
            for oid in accepted:
                del blobs[oid]
            # Rebuild tree summaries for every affected tip. Keep the other parsed blobs.
            yield from inspect(directory, incomplete, end, blobs)


def reason(error):
    detail = (getattr(error, "stderr", None) or b"").lower()
    if isinstance(detail, str):
        detail = detail.encode(errors="replace")
    if b"429" in detail or b"rate limit" in detail:
        return "rate limited"
    if isinstance(error, (TimeoutError, subprocess.TimeoutExpired)):
        return "budget exceeded"
    return type(error).__name__


def refresh(rows, previous, end, inventory=discover, reader=None, checkpoint=None):
    if reader is None:
        reader = partial(scan, budget=Recovery())
    old = previous.get("heads", {}) if previous.get("version") == VERSION else {}
    report = {"version": VERSION, "started": now(), "repos": {}, "heads": {}}
    repos, heads = report["repos"], report["heads"]
    limited = False
    for row in rows:
        repo = row["repo"]
        try:
            if limited or time.monotonic() >= end:
                raise TimeoutError()
            item = inventory(repo)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            item = {
                "repo": repo,
                "time": now(),
                "refs": {},
                "default": None,
                "error": reason(error),
            }
        limited |= item.get("error") == "rate limited"
        repos[repo] = item
        item["index_sha"] = row["head_sha"]
        for sha in item["refs"].values():
            if sha in old and not old[sha]["missing"]:
                heads[sha] = old[sha]

    # First cover likely upgrade work, then maximize the number of repositories checked.
    def priority(repo):
        refs = repos[repo]["refs"]
        lead = any(
            re.search(r"(?i)(?:^|[/_-])(?:pq|ml-dsa|txv2)(?:$|[/_-])", name)
            for name in refs
        )
        return not lead, len(refs)

    for repo in sorted(repos, key=priority):
        item = repos[repo]
        pending = set(item["refs"].values()) - heads.keys()
        if pending:
            try:
                if limited or time.monotonic() >= end:
                    raise TimeoutError()
                heads.update(reader(repo, pending, end))
                if pending - heads.keys():
                    item["error"] = "missing commit"
            except (
                OSError,
                ValueError,
                RecursionError,
                subprocess.SubprocessError,
            ) as error:
                item["error"] = reason(error)
                limited |= item["error"] == "rate limited"
        if checkpoint:
            checkpoint(report, repo)
    report["finished"] = now()
    return report


def summary(report):
    count = checked = partial = incomplete = unknown = 0
    for item in report["repos"].values():
        refs = item["refs"]
        unknown += int(bool(item.get("error")) and not refs)
        bad = bool(item.get("error") or not refs or item.get("default") not in refs)
        for sha in refs.values():
            count += 1
            if sha not in report["heads"]:
                bad = True
            elif report["heads"][sha]["missing"] or not (
                report["heads"][sha]["source"] or report["heads"][sha]["manifests"]
            ):
                partial += 1
                bad = True
            else:
                checked += 1
        incomplete += int(bad)
    excluded = sum(len(h["excluded_yarn_tools"]) for h in report["heads"].values())
    return (
        f"### {'Not checked · incomplete' if incomplete else 'Complete'} branch coverage\n\n"
        f"{checked}/{count} advertised branches checked, {partial} partial, "
        f"{count - checked - partial} unchecked. {incomplete}/{len(report['repos'])} repositories "
        f"have incomplete coverage. Repositories with unknown branch counts: {unknown}. "
        f"Vendored Yarn files outside scope across distinct heads: {excluded}. "
        "Branch signals are leads only. No release or runtime claims.\n"
    )


def guard_names(report):
    """Keep distinct aliases while withholding upstream labels flagged by the public guard."""
    if __package__:
        from .check_public import findings
    else:
        from check_public import findings

    def safe(name):
        # Include the following SHA to catch a branch ending in e.g. an API key label.
        probe = json.dumps({name: "a" * 40}).encode()
        if any(findings("branches.json", probe, public=True)):
            return (
                "~redacted-"
                + hashlib.sha256(name.encode(errors="surrogateescape")).hexdigest()
            )
        return name

    for item in report["repos"].values():
        item["refs"] = {safe(name): sha for name, sha in item["refs"].items()}
        if item.get("default"):
            item["default"] = safe(item["default"])
    for head in report["heads"].values():
        head["hits"] = {
            label: [safe(path), line] for label, (path, line) in head["hits"].items()
        }
        for field in ("missing", "excluded_yarn_tools"):
            head[field] = [safe(path) for path in head[field]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Local report and next run's cache")
    parser.add_argument("--minutes", type=int, default=75)
    args = parser.parse_args()
    rows = json.loads((ROOT / "data/scoreboard.json").read_text())["repos"]
    previous = json.loads(args.output.read_text()) if args.output.exists() else {}
    report = refresh(rows, previous, time.monotonic() + 60 * args.minutes)
    guard_names(report)
    temp = args.output.with_suffix(".tmp")
    temp.write_text(json.dumps(report, separators=(",", ":")) + "\n")
    temp.replace(args.output)
    print(summary(report))


if __name__ == "__main__":
    main()
