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
import zlib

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
FETCH_MAX_BYTES = 768 * MIB
FETCH_TIMEOUT_SEC = 180
ARCHIVE_MAX_MEMBERS = 100000
ARCHIVE_MAX_STREAM_BYTES = 4096 * MIB
ARCHIVE_MAX_EXTRACTED_BYTES = 512 * MIB
MANIFEST_MAX_BYTES = 4 * MIB


# Only these literals may cross the sandbox or appear in failure logs.
INNER = ("sandbox-check", "scratch", "archive", "pq", "constellation",
         "pq-extraction", "constellation-extraction", "compact")
OUTER = ("request", "workspace", "fetch", "sandbox-process", "sandbox-output", "receipt")
STAGE_REASONS = {
    "request": ("invalid-batch", "main-mismatch", "batch-id-mismatch"),
    "workspace": ("disk-space",),
    "fetch": (
        "max-filesize", "timeout", "http-404", "http-403", "http-429",
        "http-4xx", "http-5xx", "http-error", "connect", "tls",
        "transport", "write-error", "curl-error", "empty",
    ),
    "sandbox-process": ("timeout", "signal", "exec-error", "exit-error"),
    "sandbox-output": ("oversized", "malformed", "invalid-schema"),
    "receipt": ("invalid-schema",),
    "sandbox-check": ("identity", "network", "readonly-mount"),
    "scratch": ("scratch-limit",),
    "archive": (
        "pax-comment", "member-limit", "prefix-mismatch", "stream-limit",
        "unsafe-path", "manifest-limit", "extracted-limit",
        "duplicate-path", "missing-path", "corrupt",
    ),
    "pq": ("analysis-error",),
    "constellation": ("missing-sender", "analysis-error"),
    "pq-extraction": ("extractor-failed", "mismatch"),
    "constellation-extraction": ("extractor-failed", "mismatch"),
    "compact": ("invalid-schema",),
}
DIAGNOSTIC_RE = re.compile(
    r"Source batch incomplete \(([a-z-]+)(?:: ([a-z0-9-]+))?\)\. Preserve verified checkpoints only\."
)


class StageError(Exception):
    def __init__(self, label, reason=None):
        super().__init__(label)
        self.stage = label
        self.reason = reason


class ExpectationError(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def valid_reason(label, reason):
    return reason if isinstance(reason, str) and reason in STAGE_REASONS.get(label, ()) else None


def format_failure(error):
    if isinstance(error, StageError) and error.args and error.args[0] in INNER + OUTER:
        label = error.args[0]
        reason = valid_reason(label, getattr(error, "reason", None))
        return f"{label}: {reason}" if reason else label
    return "unknown"


def extract_diagnostic(log):
    """Return only an allowlisted diagnostic line from a failed run log."""
    for line in log.splitlines():
        match = DIAGNOSTIC_RE.search(line)
        if not match:
            continue
        label, reason = match.group(1), match.group(2)
        if label == "unknown" and reason is None:
            return "Source batch incomplete (unknown). Preserve verified checkpoints only."
        if label in INNER + OUTER:
            if reason is None:
                return f"Source batch incomplete ({label}). Preserve verified checkpoints only."
            if valid_reason(label, reason):
                return f"Source batch incomplete ({label}: {reason}). Preserve verified checkpoints only."
    return None


@contextmanager
def stage(label):
    try:
        yield
    except StageError:
        raise
    except ExpectationError as error:
        raise StageError(label, valid_reason(label, error.reason)) from None
    except Exception:
        raise StageError(label) from None


def require(ok, reason=None):
    if not ok:
        if reason is not None:
            raise ExpectationError(reason)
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
    stream_total = 0
    extracted_total = 0
    try:
        with tarfile.open(archive, "r|gz") as source:
            require(source.pax_headers.get("comment") == pin, "pax-comment")
            for i, member in enumerate(source):
                prefix, _, rel = member.name.partition("/")
                require(i < ARCHIVE_MAX_MEMBERS, "member-limit")
                require(prefix.endswith("-" + pin), "prefix-mismatch")
                require(member.size >= 0, "corrupt")
                stream_total += member.size
                require(stream_total <= ARCHIVE_MAX_STREAM_BYTES, "stream-limit")
                if not member.isfile():
                    continue
                require(rel and not rel.startswith("/") and "\\" not in rel
                        and ".." not in rel.split("/") and not member.issparse(),
                        "unsafe-path")
                if paths and not any(rel == p or rel.startswith(p + "/") for p in paths):
                    continue
                if Path(rel).name in ("Cargo.toml", "package.json"):
                    require(member.size <= MANIFEST_MAX_BYTES, "manifest-limit")
                elif member.size > 512000 or not audit.is_source_file(rel):
                    continue
                extracted_total += member.size
                require(extracted_total <= ARCHIVE_MAX_EXTRACTED_BYTES, "extracted-limit")
                extracted = source.extractfile(member)
                require(extracted is not None, "corrupt")
                dest = root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with dest.open("xb") as output:
                        shutil.copyfileobj(extracted, output)
                except FileExistsError:
                    raise ExpectationError("duplicate-path") from None
    except (tarfile.TarError, zlib.error, EOFError):
        raise ExpectationError("corrupt") from None
    require(all((root / p).exists() for p in paths), "missing-path")


def analyze(root, name, pin, binary):
    meta = dict(full_name=name, html_url="https://github.com/" + name, stars=0,
                language="", default_branch="", pushed_at="")
    with stage("pq"):
        pq = audit.analyze_checkout(ITEMS[name], root, meta, pin)
    with stage("constellation"):
        if name in constellation.SENDERS:
            require((root / constellation.SENDERS[name]).is_file(), "missing-sender")
        con = dict(repo=name, head_sha=pin, **constellation.analyze(root, name, pin))
    for index, row, label in zip(KEYS, (pq, con), ("pq-extraction", "constellation-extraction"), strict=True):
        with stage(label):
            try:
                row["source_check"] = verify_sources(binary, root, index, row)
            except RuntimeError:
                raise ExpectationError("extractor-failed") from None
            except ValueError:
                raise ExpectationError("mismatch") from None
    with stage("compact"):
        try:
            return validate([compact("scoreboard", pq), compact("constellation", con)])
        except ValueError:
            raise ExpectationError("invalid-schema") from None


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
            if proc.returncode == 1 and marker.startswith(b"failed ") and marker.endswith(b"\n"):
                try:
                    parts = marker[7:-1].decode("ascii").split(" ")
                except UnicodeDecodeError:
                    parts = []
                if len(parts) == 1 and parts[0] in INNER:
                    raise StageError(parts[0])
                if len(parts) == 2 and parts[0] in INNER and valid_reason(parts[0], parts[1]):
                    raise StageError(parts[0], parts[1])
            if startup_diagnostic:
                diagnostic.seek(0)
                startup_diagnostic(proc.returncode, diagnostic.read(4096))
            proc_reason = ("timeout" if proc.returncode == 124
                           else "signal" if proc.returncode < 0
                           else "exec-error" if proc.returncode in (126, 127)
                           else "exit-error")
            raise StageError("sandbox-process", proc_reason)
        with stage("sandbox-output"):
            raw = output.read(12002)
            require(len(raw) <= 12001, "oversized")
            try:
                parsed = json.loads(raw)
            except (ValueError, UnicodeDecodeError):
                raise ExpectationError("malformed") from None
            try:
                return validate(parsed)
            except ValueError:
                raise ExpectationError("invalid-schema") from None


def parse():
    import resource
    import socket
    try:
        with stage("sandbox-check"):
            resource.setrlimit(resource.RLIMIT_AS, (3 * 1024*MIB,) * 2)
            resource.setrlimit(resource.RLIMIT_FSIZE, (256*MIB,) * 2)
            require(os.getuid() == os.getgid() == os.geteuid() == os.getegid() == 65534, "identity")
            require({name for _, name in socket.if_nameindex()} <= {"lo"}, "network")
            for mount in ("/app", "/snapshot"):
                require(os.statvfs(mount).f_flag & os.ST_RDONLY, "readonly-mount")
            name, pin = sys.argv[1:]
        with stage("scratch"), tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            fs = os.statvfs(tmp)
            require(0 < fs.f_blocks * fs.f_frsize <= 1024 * MIB, "scratch-limit")
            with stage("archive"):
                select("/snapshot", Path(tmp), name, pin)
            result = analyze(Path(tmp), name, pin, "/app/extract")
        print(encode(result))
    except StageError as error:
        if error.args and error.args[0] in INNER:
            reason = valid_reason(error.args[0], error.reason)
            if reason:
                print("failed", error.args[0], reason)
            else:
                print("failed", error.args[0])
        sys.exit(1)


def _http_status_reason(code):
    if code == b"404":
        return "http-404"
    if code == b"403":
        return "http-403"
    if code == b"429":
        return "http-429"
    if code.startswith(b"5"):
        return "http-5xx"
    if code.startswith(b"4"):
        return "http-4xx"
    return "http-error"


def _classify_fetch(returncode, http_code_raw, path):
    size = path.stat().st_size if path.exists() else 0
    trimmed = http_code_raw.strip()
    code = trimmed if re.fullmatch(rb"[0-9]{3}", trimmed) else b""
    if returncode == 0:
        if code != b"200":
            return _http_status_reason(code)
        if size <= 0:
            return "empty"
        if size > FETCH_MAX_BYTES:
            return "max-filesize"
        return None
    if returncode == 63 or (returncode == 56 and size >= FETCH_MAX_BYTES):
        return "max-filesize"
    if code.startswith((b"4", b"5")):
        return _http_status_reason(code)
    if returncode == 28:
        return "timeout"
    if returncode == 22:
        return "http-error"
    if returncode in (6, 7):
        return "connect"
    if returncode in (35, 51, 58, 60, 77, 80, 90):
        return "tls"
    if returncode in (18, 52, 55, 56):
        return "transport"
    if returncode == 23:
        return "write-error"
    return "curl-error"


def fetch(name, pin, path):
    if name == "solana-foundation/anchor":
        name = "otter-sec/anchor"
    url = f"https://codeload.github.com/{name}/tar.gz/{pin}"
    try:
        proc = subprocess.run(
            ["curl", "-q", "--fail", "--silent", "--max-time", str(FETCH_TIMEOUT_SEC),
             "--max-filesize", str(FETCH_MAX_BYTES), "-o", str(path),
             "-w", "%{http_code}", url],
            check=False, timeout=FETCH_TIMEOUT_SEC + 30,
            env={"PATH": "/usr/bin:/bin"}, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        raise ExpectationError("timeout") from None
    reason = _classify_fetch(proc.returncode, proc.stdout or b"", Path(path))
    if reason is not None:
        raise ExpectationError(reason)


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
        try:
            request = batch(json.loads(os.environ["BATCH"]))
        except (KeyError, ValueError):
            raise ExpectationError("invalid-batch") from None
        require(request["main"] == os.environ["GITHUB_SHA"], "main-mismatch")
        require(digest(request) == os.environ["BATCH_ID"], "batch-id-mismatch")
        trusted_dir = Path(os.environ["RUNNER_TEMP"]) / "trusted"

    def scan(name, pin):
        with stage("workspace"), tempfile.TemporaryDirectory() as tmp:
            require(shutil.disk_usage(trusted_dir).free >= 3 * 1024*MIB, "disk-space")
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
        detail = format_failure(error)
        sys.exit(f"Source batch incomplete ({detail}). Preserve verified checkpoints only.")


if __name__ == "__main__":
    main()
