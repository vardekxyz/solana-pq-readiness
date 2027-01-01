"""One bounded, source-only batch. Only fixed-schema observations may reach stdout."""
from contextlib import contextmanager, nullcontext
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

import audit
import constellation
from verification.check import KEYS, rules
from verification.source import verify_sources

REPO = "vardekxyz/solana-pq-readiness"
OWNER = ("0xNyk", 93952610)
WORKFLOW = ".github/workflows/paired-source.yml"
ITEMS = {item[1]: item for item in audit.REPOS}
LIMIT = 16
MIB = 1024 * 1024


# Only these literals may cross the sandbox or appear in failure logs.
INNER = ("sandbox-check", "scratch", "archive", "pq", "constellation",
         "pq-extraction", "constellation-extraction", "compact")
OUTER = ("request", "workspace", "fetch", "sandbox-process", "sandbox-output", "receipt")


class StageError(Exception):
    pass


@contextmanager
def stage(label):
    try:
        yield
    except StageError:
        raise
    except Exception:
        raise StageError(label) from None


def require(ok):
    if not ok:
        raise ValueError("invalid paired scan input or receipt")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def trusted(repo, commit, actors, sha):
    require(repo["id"] == 1520028565 and repo["full_name"] == REPO
            and repo["private"] is False and repo["visibility"] == "public"
            and repo["default_branch"] == "main" and repo["archived"] is False)
    require(re.fullmatch("[0-9a-f]{40}", sha) and commit["sha"] == sha
            and commit["commit"]["verification"]["verified"] is True
            and commit["commit"]["verification"]["reason"] == "valid")
    require(len(actors) == 2 and all((a["login"], a["id"]) == OWNER for a in actors))


def batch(value):
    require(set(value) == {"day", "main", "pins", "sequence"} and len(encode(value)) <= 4096)
    require(dt.date.fromisoformat(value["day"]).isoformat() == value["day"])
    require(re.fullmatch("[a-f0-9]{40}", value["main"]))
    require(type(value["sequence"]) is int and 0 <= value["sequence"] < 1000)
    pins = value["pins"]
    require(type(pins) is list and 1 <= len(pins) <= LIMIT)
    for pair in pins:
        require(type(pair) is list and len(pair) == 2 and pair[0] in ITEMS
                and re.fullmatch("[a-f0-9]{40}", pair[1]))
    require(len({p[0] for p in pins}) == len(pins))
    return value


def compact(index, result):
    keys = KEYS[index].split()
    require(set(result["checks"]) == set(keys))
    return [result["source_check"], result["scanner_inputs"],
            [result["checks"][k]["points"] for k in keys]]


def validate(data):
    require(type(data) is list and len(data) == 2)
    for index, (check, facts, points) in zip(KEYS, data, strict=True):
        require(set(check) == {"files", "manifests", "sha256"})
        require(type(check["files"]) is int and 0 < check["files"] <= 100000)
        require(type(check["manifests"]) is int and 0 <= check["manifests"] <= 100000)
        require(index != "constellation" or check["manifests"] == 0)
        require(re.fullmatch("[a-f0-9]{64}", check["sha256"]))
        rules(index, facts)
        require(type(points) is list and len(points) == 5
                and all(type(p) is int and p in (0, 10, 20) for p in points))
    require(len(encode(data)) <= 12000)
    return data


def select(archive, root, name, pin):
    """Materialize regular source and manifests only, never extract archive metadata."""
    paths = audit.SOLANA_PATHS.get(name, [])
    total = 0
    with tarfile.open(archive, "r|gz") as source:
        require(source.pax_headers.get("comment") == pin)
        for i, member in enumerate(source):
            prefix, _, rel = member.name.partition("/")
            total += member.size
            require(i < 100000 and prefix.endswith("-" + pin) and total <= 1024 * MIB)
            if not member.isfile():
                continue
            require(rel and not rel.startswith("/") and "\\" not in rel
                    and ".." not in rel.split("/") and not member.issparse())
            if paths and not any(rel == p or rel.startswith(p + "/") for p in paths):
                continue
            if Path(rel).name in ("Cargo.toml", "package.json"):
                require(member.size <= 4 * MIB)
            elif member.size > 512000 or not audit.is_source_file(rel):
                continue
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as output:
                shutil.copyfileobj(source.extractfile(member), output)
    require(all((root / p).exists() for p in paths))


def analyze(root, name, pin, binary):
    meta = dict(full_name=name, html_url="https://github.com/" + name, stars=0,
                language="", default_branch="", pushed_at="")
    with stage("pq"):
        pq = audit.analyze_checkout(ITEMS[name], root, meta, pin)
    with stage("constellation"):
        if name in constellation.SENDERS:
            require((root / constellation.SENDERS[name]).is_file())
        con = dict(repo=name, head_sha=pin, **constellation.analyze(root, name, pin))
    for index, row, label in zip(KEYS, (pq, con), ("pq-extraction", "constellation-extraction"), strict=True):
        with stage(label):
            row["source_check"] = verify_sources(binary, root, index, row)
    with stage("compact"):
        return validate([compact("scoreboard", pq), compact("constellation", con)])


def isolated(name, pin, archive, trusted_dir, *, startup_diagnostic=None):
    # No runner environment, checkout, Git metadata, sockets or network in the parser.
    # Resolve private input paths as their runner owner. Require a user namespace
    # for the inner 65534 identity, with no privileged or unsandboxed fallback.
    require(os.getuid() == os.geteuid() != 0)
    args = ["/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--die-with-parent", "--new-session",
            "--clearenv", "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp",
            # Lean starts main on a separate stack. Bound its stack request
            # and task pool independently of the runner's CPU count.
            "--setenv", "LEAN_NUM_THREADS", "1", "--setenv", "LEAN_STACK_SIZE_KB", "262144",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--dev", "/dev", "--proc", "/proc", "--size", str(1024*MIB), "--tmpfs", "/tmp",
            "--ro-bind", str(trusted_dir), "/app", "--ro-bind", str(archive), "/snapshot",
            "--chdir", "/app", "--gid", "65534", "--uid", "65534", "--cap-drop", "ALL",
            "/usr/bin/python3", "-I", "-B", "-c",
            "import sys; sys.path.insert(0,'/app'); from scripts.paired_scan import parse; parse()",
            name, pin]
    # Production discards stderr. Only the inert integration test classifies a prefix.
    errors = tempfile.TemporaryFile() if startup_diagnostic else nullcontext(subprocess.DEVNULL)
    with tempfile.TemporaryFile() as output, errors as diagnostic:
        proc = subprocess.run(["timeout", "-k", "10", "360", "prlimit", "--fsize=268435456", *args],
                              stdout=output, stderr=diagnostic,
                              check=False)
        output.seek(0)
        if proc.returncode:
            marker = output.read(64)
            for label in INNER:
                if proc.returncode == 1 and marker == f"failed {label}\n".encode():
                    raise StageError(label)
            if startup_diagnostic:
                diagnostic.seek(0)
                startup_diagnostic(proc.returncode, diagnostic.read(4096))
            raise StageError("sandbox-process")
        with stage("sandbox-output"):
            raw = output.read(12002)
            require(len(raw) <= 12001)
            return validate(json.loads(raw))


def parse():
    import resource
    import socket
    try:
        with stage("sandbox-check"):
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024*MIB,) * 2)
            resource.setrlimit(resource.RLIMIT_FSIZE, (256*MIB,) * 2)
            require(os.getuid() == os.getgid() == os.geteuid() == os.getegid() == 65534)
            require({name for _, name in socket.if_nameindex()} <= {"lo"})
            for mount in ("/app", "/snapshot"):
                require(os.statvfs(mount).f_flag & os.ST_RDONLY)
            name, pin = sys.argv[1:]
        with stage("scratch"), tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            fs = os.statvfs(tmp)
            require(0 < fs.f_blocks * fs.f_frsize <= 1024 * MIB)
            with stage("archive"):
                select("/snapshot", Path(tmp), name, pin)
            result = analyze(Path(tmp), name, pin, "/app/extract")
        print(encode(result))
    except StageError as error:
        if error.args[0] in INNER:
            print("failed", error.args[0])
        sys.exit(1)


def fetch(name, pin, path):
    if name == "solana-foundation/anchor":
        name = "otter-sec/anchor"
    url = f"https://codeload.github.com/{name}/tar.gz/{pin}"
    subprocess.run(["curl", "-q", "--fail", "--silent", "--max-time", "120",
                    "--max-filesize", str(256*MIB), "-o", str(path), url],
                   check=True, env={"PATH": "/usr/bin:/bin"}, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)
    require(0 < path.stat().st_size <= 256*MIB)


def emit(request, scan):
    chain = digest(request)
    for i, (name, pin) in enumerate(request["pins"]):
        result = validate(scan(name, pin))
        row = [i, dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), result]
        chain = digest([chain, row])
        print("SOLPQ1 " + encode([chain, row]), flush=True)
    print("SOLPQ1 " + encode([chain, len(request["pins"])]), flush=True)


def run():
    with stage("request"):
        request = batch(json.loads(os.environ["BATCH"]))
        require(request["main"] == os.environ["GITHUB_SHA"])
        require(digest(request) == os.environ["BATCH_ID"])
        trusted_dir = Path(os.environ["RUNNER_TEMP"]) / "trusted"

    def scan(name, pin):
        with stage("workspace"), tempfile.TemporaryDirectory() as tmp:
            require(shutil.disk_usage(trusted_dir).free >= 3 * 1024*MIB)
            archive = Path(tmp) / "source.gz"
            with stage("fetch"):
                fetch(name, pin, archive)
            with stage("sandbox-process"):
                return isolated(name, pin, archive, trusted_dir)

    with stage("receipt"):
        emit(request, scan)


def main():
    try:
        run()
    except Exception as error:
        label = "unknown"
        if isinstance(error, StageError) and error.args and error.args[0] in INNER + OUTER:
            label = error.args[0]
        sys.exit(f"Source batch incomplete ({label}). Preserve verified checkpoints only.")


if __name__ == "__main__":
    main()
