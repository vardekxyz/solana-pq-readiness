#!/usr/bin/env python3
"""Offline privacy checks for Git's index and the public site. Never print matched text."""

import argparse
import hashlib
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path, PurePosixPath

# Keep examples reviewable. The same content checks apply to examples and test data.
EXAMPLES = {".env.example", ".env.sample"}
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_GZIP_BYTES = 32 * 1024 * 1024
MAX_GZIP_MEMBERS = 16
READ_CHUNK_BYTES = 65536
PRIVATE = {
    "budget.json",
    "credentials.json",
    "auth.json",
    "id_rsa",
    "id_ed25519",
    ".npmrc",
    ".netrc",
    ".pypirc",
    "cookies.txt",
    "keypair.json",
    "wallet-key.json",
}
LOCAL = {
    ".scratch",
    ".devgod",
    ".vercel",
    ".ssh",
    ".aws",
    ".gnupg",
    ".idea",
    ".claude",
    ".cursor",
    ".orca",
    ".codex",
    ".gemini",
    ".vscode",
}
SUFFIX = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".har",
    ".log",
    ".sqlite",
    ".sqlite3",
    ".sqlite-wal",
    ".sqlite-shm",
    ".db",
    ".db-wal",
    ".db-shm",
    ".plist",
    ".ndjson",
)
OCTET = rb"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
RULES = {
    "private key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "access token": rb"(?:gh[pousr]_[a-zA-Z0-9]{30,}|github_pat_[a-zA-Z0-9_]{40,}|AKIA[A-Z0-9]{16}|xox[baprs]-[a-zA-Z0-9-]{20,}|sk-(?:proj-)?[a-zA-Z0-9_-]{32,}|npm_[a-zA-Z0-9]{36}|pypi-[a-zA-Z0-9_-]{40,}|AIza[0-9A-Za-z_-]{35}|sb_secret_[a-zA-Z0-9_-]{20,}|(?:sk|rk)_live_[a-zA-Z0-9]{20,}|whsec_[a-zA-Z0-9]{24,})",
    "provider credential": rb"""(?i:(?:api[_-]?key|x-token|helius_project_id|helius_api_key|access_token|authorization)["']?\s*[:=]\s*["']?(?:bearer\s+)?(?!process\.env\.|os\.environ)[a-z0-9._~+%/-]{20,})""",
    "rpc credential url": rb"""(?i:(?:https?|wss?)://[^"'\s<>]{1,120}(?:[?&](?:api[-_]?key|apikey|x-token)=(?!<redacted>|\$\{|\$)[a-z0-9._~-]{12,}|(?:helius-rpc\.com|quiknode\.pro|alchemy\.com|rpcpool\.com|syndica\.io|chainstack\.com|triton\.one)(?:/[^\s"'<>]{0,80})?(?:/v[12]/[a-z0-9_-]{20,}|/[0-9a-f]{32,})))""",
    "basic auth url": rb"""https?://[A-Za-z0-9._%+-]{1,64}:[^@\s/"'<>]{1,128}@[A-Za-z0-9.-]{2,128}""",
    "solana keypair": rb"\[\s*" + OCTET + rb"(?:\s*,\s*" + OCTET + rb"){63}\s*\]",
    "operator identifier": rb"""(?i:(?:["']?projectId["']?\s*:\s*["']|/admin/projects/)[a-f0-9-]{24,})""",
    "local path": rb"""(?:/Users/|/home/|[A-Za-z]:\\+Users\\+|/Volumes/|/(?:private/)?var/folders/)[a-zA-Z0-9._-]+[/\\]""",
    "private network": rb"(?i:(?<![0-9a-zA-Z._-])(?:192\.168\."
    + OCTET
    + rb"\."
    + OCTET
    + rb"|10\."
    + OCTET
    + rb"\."
    + OCTET
    + rb"\."
    + OCTET
    + rb"|172\.(?:1[6-9]|2\d|3[0-1])\."
    + OCTET
    + rb"\."
    + OCTET
    + rb"|100\.(?:6[4-9]|[7-9]\d|1[0-1]\d|12[0-7])\."
    + OCTET
    + rb"\."
    + OCTET
    + rb")(?![0-9a-zA-Z._-])|\b[a-z0-9-]+\.ts\.net\b)",
    "vault reference": rb"op:" rb"//[^\s/]+/[^\s/]+/",
    "personal mailbox": rb"(?i:[a-z0-9._%+-]{1,64}@(?:(?:gmail|googlemail|icloud|me|mac|outlook|hotmail|live|protonmail|yahoo|fastmail)\.com|(?:proton|pm)\.me)\b)",
    "chat transcript": rb"\[\d\d?/\d\d?/\d{2,4} \d\d?:\d\d(?::\d\d)?\] [^\n:]{1,60}:",
}
HINTS = {
    "private key": (b"private key",),
    "access token": (
        b"gh",
        b"github_pat_",
        b"akia",
        b"xox",
        b"sk-",
        b"npm_",
        b"pypi-",
        b"aiza",
        b"sb_secret_",
        b"sk_live_",
        b"rk_live_",
        b"whsec_",
    ),
    "provider credential": (
        b"apikey",
        b"api_key",
        b"api-key",
        b"x-token",
        b"helius_project_id",
        b"access_token",
        b"authorization",
    ),
    "rpc credential url": (
        b"api-key=",
        b"api_key=",
        b"apikey=",
        b"x-token=",
        b"helius-rpc.com",
        b"quiknode.pro",
        b"alchemy.com",
        b"rpcpool.com",
        b"syndica.io",
        b"chainstack.com",
        b"triton.one",
    ),
    "basic auth url": (b"://",),
    "solana keypair": (b"[",),
    "operator identifier": (b"projectid", b"/admin/projects/"),
    "local path": (b"users", b"/home/", b"/volumes/", b"/var/folders/"),
    "private network": (
        b"192.168.",
        b"10.",
        b"172.1",
        b"172.2",
        b"172.3",
        b"100.6",
        b"100.7",
        b"100.8",
        b"100.9",
        b"100.10",
        b"100.11",
        b"100.12",
        b".ts.net",
    ),
    "vault reference": (b"op://",),
    "personal mailbox": (
        b"@gmail.",
        b"@googlemail.",
        b"@icloud.",
        b"@me.",
        b"@mac.",
        b"@outlook.",
        b"@hotmail.",
        b"@live.",
        b"@protonmail.",
        b"@proton.me",
        b"@pm.me",
        b"@yahoo.",
        b"@fastmail.",
    ),
    "chat transcript": (b"] ",),
}
PATTERNS = [(name, re.compile(pattern)) for name, pattern in RULES.items()]
# Public JSON metadata should never include the operator's policy or a usage response.
USAGE = re.compile(
    rb'(?i:"(?:apiKey|api_key|access_token|clientSecret|projectId|dailyBlocks|dailyRpcTargets|grpcCredits|creditsRemaining|creditCycle|creditsUsed|reservePlanCredits|bufferCredits|totalCredits)"\s*:)'
)


def private_path(path):
    parts = PurePosixPath(path.lower()).parts
    name = parts[-1]
    return (
        any(part in LOCAL for part in parts)
        or name in PRIVATE
        or name.endswith(SUFFIX)
        or (
            name.startswith(".env")
            and name not in EXAMPLES
            and not name.endswith(".example")
        )
        or path.lower().startswith(("replay/laserstream/out/", "out/"))
    )


def _gzip_header_issues(data):
    """Inspect one gzip member header for embedded metadata without quoting values."""
    if len(data) < 10 or data[:2] != b"\x1f\x8b" or data[2] != 8:
        return ["invalid archive"]
    flg = data[3]
    if flg & 0xE0:
        return ["invalid archive"]
    pos = 10
    issues = []
    if flg & 0x04:  # FEXTRA
        if pos + 2 > len(data):
            return ["invalid archive"]
        xlen = struct.unpack("<H", data[pos : pos + 2])[0]
        pos += 2 + xlen
        if pos > len(data):
            return ["invalid archive"]
    if flg & 0x08:  # FNAME
        end = data.find(b"\x00", pos)
        if end == -1:
            return ["invalid archive"]
        issues.append("archive metadata")
        pos = end + 1
    if flg & 0x10:  # FCOMMENT
        end = data.find(b"\x00", pos)
        if end == -1:
            return ["invalid archive"]
        issues.append("archive metadata")
        pos = end + 1
    if flg & 0x02:  # FHCRC
        pos += 2
        if pos > len(data):
            return ["invalid archive"]
    return issues


def _bounded_gunzip(data, max_bytes=None):
    """Decompress single- or multi-member gzip with a strict byte ceiling."""
    if max_bytes is None:
        max_bytes = MAX_GZIP_BYTES
    issues = []
    chunks = []
    remaining = max_bytes
    stream = data
    members = 0
    while stream:
        members += 1
        if members > MAX_GZIP_MEMBERS:
            issues.append("oversized archive")
            return issues, None
        header_issues = _gzip_header_issues(stream)
        issues.extend(header_issues)
        if "invalid archive" in header_issues:
            return issues, None
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        offset = 0
        try:
            while offset < len(stream):
                piece = stream[offset : offset + READ_CHUNK_BYTES]
                offset += len(piece)
                out = decomp.decompress(piece, remaining + 1)
                if len(out) > remaining:
                    issues.append("oversized archive")
                    return issues, None
                remaining -= len(out)
                if out:
                    chunks.append(out)
                if decomp.unconsumed_tail:
                    issues.append("oversized archive")
                    return issues, None
                if decomp.eof:
                    stream = decomp.unused_data + stream[offset:]
                    break
            else:
                tail = decomp.flush(remaining + 1)
                if len(tail) > remaining:
                    issues.append("oversized archive")
                    return issues, None
                remaining -= len(tail)
                if tail:
                    chunks.append(tail)
                if not decomp.eof:
                    issues.append("invalid archive")
                    return issues, None
                stream = decomp.unused_data
        except zlib.error:
            issues.append("invalid archive")
            return issues, None
    return issues, b"".join(chunks)


def _image_metadata_issues(path, data):
    """Check binary image containers and SVGs for embedded metadata chunks."""
    lower_path = path.lower()
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        pos = 8
        while pos + 12 <= len(data):
            clen = struct.unpack(">I", data[pos : pos + 4])[0]
            ctype = data[pos + 4 : pos + 8]
            next_pos = pos + 12 + clen
            if next_pos > len(data):
                break
            if ctype in (b"tEXt", b"zTXt", b"iTXt", b"eXIf"):
                yield "image metadata"
                return
            pos = next_pos
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        pos = 12
        while pos + 8 <= len(data):
            ctype = data[pos : pos + 4]
            clen = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
            next_pos = pos + 8 + clen + (clen & 1)
            if next_pos > len(data):
                break
            if ctype in (b"EXIF", b"XMP "):
                yield "image metadata"
                return
            pos = next_pos
    elif data.startswith(b"\xff\xd8"):
        pos = 2
        while pos + 4 <= len(data) and data[pos] == 0xFF:
            marker = data[pos + 1]
            if marker in (0xDA, 0xD9):  # SOS / EOI
                break
            if 0xD0 <= marker <= 0xD8 or marker == 0x01:
                pos += 2
                continue
            seg_len = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
            if seg_len < 2 or pos + 2 + seg_len > len(data):
                break
            seg = data[pos + 4 : pos + 2 + seg_len]
            if marker == 0xFE or (
                marker == 0xE1
                and (seg.startswith(b"Exif\x00\x00") or b"http://ns.adobe.com/xap" in seg[:64])
            ):
                yield "image metadata"
                return
            pos += 2 + seg_len
    elif lower_path.endswith(".svg") and b"<metadata" in data.lower():
        yield "image metadata"


def _content_findings(path, payload, public=False):
    lower = payload.lower()
    if (
        public
        and (
            b'"apikey' in lower
            or b'"api_key' in lower
            or b'"access_token' in lower
            or b'"clientsecret' in lower
            or b'"projectid' in lower
            or b'"dailyblocks' in lower
            or b'"dailyrpctargets' in lower
            or b'"grpccredits' in lower
            or b'"creditsremaining' in lower
            or b'"creditcycle' in lower
            or b'"creditsused' in lower
            or b'"reserveplancredits' in lower
            or b'"buffercredits' in lower
            or b'"totalcredits' in lower
        )
        and USAGE.search(payload)
    ):
        yield "operator telemetry"
    for label, pattern in PATTERNS:
        if not any(token in lower for token in HINTS[label]):
            continue
        if label == "basic auth url" and b"@" not in lower:
            continue
        if label == "solana keypair" and payload.count(b",") < 63:
            continue
        match = pattern.search(payload)
        if match:
            # Preserve the two synthetic unit-test fixtures that exercise redaction/rejection.
            if (
                label in ("provider credential", "rpc credential url")
                and path == "replay/laserstream/test/model.test.ts"
                and not pattern.search(payload.replace(b"unit-test-placeholder-key", b""))
            ):
                continue
            if (
                label == "basic auth url"
                and path == "tests/test_edgenet_observe.py"
                and not pattern.search(
                    payload.replace(b"http://" b"user:pass@127.0.0.1:8899", b"")
                )
            ):
                continue
            yield label


def findings(path, data, public=False):
    seen = set()

    def emit(reason):
        if reason not in seen:
            seen.add(reason)
            return True
        return False

    npm_config = (
        data is not None
        and path in ("compat/callers/.npmrc", "compat/providers/.npmrc")
        and all(
            line.startswith(b"#")
            or line.strip() in (b"", b"ignore-scripts=true", b"legacy-peer-deps=true")
            for line in data.splitlines()
        )
    )
    if private_path(path) and not npm_config and emit("local artifact"):
        yield "local artifact"
    if (
        data is not None
        and path.lower().endswith(".npmrc")
        and npm_config
        and b"_auth" in data.lower()
        and emit("registry credential")
    ):
        yield "registry credential"
    if public and path.lower().endswith(".map") and emit("source map"):
        yield "source map"

    # Check the file name too, without including it in diagnostics.
    path_bytes = path.encode()
    if data is None or len(data) > MAX_FILE_BYTES:
        for reason in _content_findings(path, path_bytes, public):
            if emit(reason):
                yield reason
        if emit("oversized file"):
            yield "oversized file"
        return

    for reason in _image_metadata_issues(path, data):
        if emit(reason):
            yield reason

    if path.lower().endswith(".gz") or data[:2] == b"\x1f\x8b":
        for reason in _content_findings(path, path_bytes, public):
            if emit(reason):
                yield reason
        gz_issues, decompressed = _bounded_gunzip(data)
        for reason in gz_issues:
            if emit(reason):
                yield reason
        if decompressed is not None:
            for reason in _content_findings(path, decompressed, public):
                if emit(reason):
                    yield reason
        return

    for reason in _content_findings(path, path_bytes + b"\n" + data, public):
        if emit(reason):
            yield reason


def _read_bounded_file(path, max_bytes=None):
    if max_bytes is None:
        max_bytes = MAX_FILE_BYTES
    if path.stat().st_size > max_bytes:
        return None
    with path.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if len(data) > max_bytes:
        return None
    return data


def staged():
    entries = subprocess.check_output(["git", "ls-files", "-s", "-z"]).split(b"\0")
    with subprocess.Popen(
        ["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as git:
        for entry in entries:
            if not entry:
                continue
            meta, raw = entry.split(b"\t", 1)
            mode, oid, stage = meta.split()
            if mode not in (b"100644", b"100755") or stage != b"0":
                raise ValueError("Unexpected Git entry")
            git.stdin.write(oid + b"\n")
            git.stdin.flush()
            _, kind, size = git.stdout.readline().split()
            blob_size = int(size)
            if kind != b"blob":
                raise ValueError("Incomplete Git object")
            if blob_size > MAX_FILE_BYTES:
                remaining = blob_size
                while remaining > 0:
                    chunk = git.stdout.read(min(READ_CHUNK_BYTES, remaining))
                    if not chunk:
                        raise ValueError("Incomplete Git object")
                    remaining -= len(chunk)
                if git.stdout.read(1) != b"\n":
                    raise ValueError("Incomplete Git object")
                yield raw.decode("utf8"), None
                continue
            data = git.stdout.read(blob_size)
            if len(data) != blob_size or git.stdout.read(1) != b"\n":
                raise ValueError("Incomplete Git object")
            yield raw.decode("utf8"), data
    if git.returncode:
        raise ValueError("Git read failed")


def exported(root):
    if root.is_file() and not root.is_symlink():
        yield root.name, _read_bounded_file(root)
        return
    if not root.is_dir() or root.is_symlink():
        raise ValueError("Missing export")
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Symlink in export")
        if path.is_file():
            yield path.relative_to(root).as_posix(), _read_bounded_file(path)


def check(files, public=False):
    failed = False
    count = 0
    for path, data in files:
        count += 1
        for reason in findings(path, data, public or path.startswith("public/")):
            # A path itself may contain private information.
            tag = hashlib.sha256(path.encode()).hexdigest()[:12]
            print(f"Blocked file #{count} ({tag}): {reason}", file=sys.stderr)
            failed = True
    if not count:
        raise ValueError("Empty file list")
    if failed:
        return 1
    print(f"Privacy checks passed for {count} files")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    try:
        if args.export:
            return check(exported(args.export), True)
        return check(staged())
    except (OSError, ValueError, subprocess.SubprocessError):
        print("Privacy check could not read all files", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
