import contextlib
import gzip
import io
import os
import re
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

import scripts.check_public as check_public
from scripts.check_public import LOCAL, PRIVATE, SUFFIX, check, exported, findings, staged


def _make_gzip(payload: bytes, *, filename: bytes | None = None, comment: bytes | None = None) -> bytes:
    flg = 0
    extra = bytearray()
    if filename is not None:
        flg |= 0x08
        extra.extend(filename + b"\x00")
    if comment is not None:
        flg |= 0x10
        extra.extend(comment + b"\x00")
    comp = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -zlib.MAX_WBITS)
    body = comp.compress(payload) + comp.flush()
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    trailer = struct.pack("<II", crc, len(payload) & 0xFFFFFFFF)
    return b"\x1f\x8b\x08" + bytes([flg]) + b"\x00\x00\x00\x00\x00\xff" + bytes(extra) + body + trailer


def _make_png(chunks: list[tuple[bytes, bytes]]) -> bytes:
    out = bytearray(b"\x89PNG\r\n\x1a\n")
    for ctype, cdata in chunks:
        out.extend(struct.pack(">I", len(cdata)) + ctype + cdata + struct.pack(">I", zlib.crc32(ctype + cdata) & 0xFFFFFFFF))
    return bytes(out)


def _make_webp(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = bytearray(b"WEBP")
    for ctype, cdata in chunks:
        body.extend(ctype + struct.pack("<I", len(cdata)) + cdata)
        if len(cdata) & 1:
            body.append(0)
    return b"RIFF" + struct.pack("<I", len(body)) + bytes(body)


class PublicationGuard(unittest.TestCase):
    def test_prefilters_cover_every_credential_and_telemetry_spelling(self):
        for key in [
            "apikey",
            "api_key",
            "api-key",
            "x-token",
            "helius_project_id",
            "helius_api_key",
            "access_token",
            "authorization",
        ]:
            self.assertIn(
                "provider credential",
                list(findings("example.txt", (key + "=" + "a" * 20).encode())),
            )
        for key in [
            "apiKey",
            "api_key",
            "access_token",
            "clientSecret",
            "projectId",
            "dailyBlocks",
            "dailyRpcTargets",
            "grpcCredits",
            "creditsRemaining",
            "creditCycle",
            "creditsUsed",
            "reservePlanCredits",
            "bufferCredits",
            "totalCredits",
        ]:
            self.assertIn(
                "operator telemetry",
                list(findings("snapshot.json", ('{"' + key + '": 1}').encode(), True)),
            )

    def test_operator_files_and_export_fields(self):
        for path in [
            "public/snapshot.sqlite-wal",
            "tmp/budget.json",
            ".env.local",
            "replay/laserstream/out/cache.json",
            "logs/capture.har",
            "debug/key.pem",
            ".claude/settings.json",
            ".cursor/rules.md",
            ".orca/state.json",
            ".codex/config.toml",
            ".gemini/settings.json",
            ".vscode/settings.json",
        ]:
            self.assertIn("local artifact", list(findings(path, b"")))
        self.assertIn("source map", list(findings("bundle.js.map", b"", True)))
        self.assertIn(
            "operator telemetry",
            list(findings("snapshot.json", b'{"creditsUsed":42}', True)),
        )
        self.assertFalse(
            list(
                findings(
                    "sample.json", b'{"support":{"category":"complimentary"}}', True
                )
            )
        )

    def test_private_context_markers(self):
        keypair = b"[" + b",".join(str(i % 256).encode() for i in range(64)) + b"]"
        for value, expected in [
            (b"op:" + b"//vault/item/field", "vault reference"),
            (b"/Users/" + b"example/work", "local path"),
            (b"/Volumes/" + b"PrivateDisk/export", "local path"),
            (b"/private/var/folders/" + b"ab/tmp", "local path"),
            (b"[01/01/" + b"30 12:00] Person: message", "chat transcript"),
            (b"sample" + b"@gmail.com", "personal mailbox"),
            (b"sample" + b"@googlemail.com", "personal mailbox"),
            (b"sample" + b"@proton.me", "personal mailbox"),
            (b"sample" + b"@pm.me", "personal mailbox"),
            (b"sample" + b"@fastmail.com", "personal mailbox"),
            (b"-----BEGIN " + b"PRIVATE KEY-----", "private key"),
            (b"ghp_" + b"a" * 36, "access token"),
            (b"npm_" + b"a" * 36, "access token"),
            (b"sb_secret_" + b"a" * 24, "access token"),
            (b"https://" + b"alice:secretpass@rpc.example.invalid", "basic auth url"),
            (b"https://" + b"mainnet.helius-rpc.com/?api-key=" + b"a" * 24, "rpc credential url"),
            (b"https://" + b"node.quiknode.pro/" + b"a" * 40 + b"/", "rpc credential url"),
            (keypair, "solana keypair"),
            (b"ssh " + b"100.64." + b"0.12", "private network"),
            (b"https://" + b"node.tail1234" + b".ts.net", "private network"),
        ]:
            self.assertIn(expected, list(findings("notes.md", value)), msg=expected)

    def test_preserves_intentional_fixtures_and_public_links(self):
        self.assertEqual(
            list(
                findings(
                    "replay/laserstream/test/model.test.ts",
                    b'redact("failed https://mainnet.helius-rpc.com/?api-key='
                    + b'unit-test-placeholder-key x")',
                )
            ),
            [],
        )
        self.assertEqual(
            list(
                findings(
                    "tests/test_edgenet_observe.py",
                    b'validate_local_rpc("http://' + b'user:pass@127.0.0.1:8899")',
                )
            ),
            [],
        )
        self.assertEqual(
            list(
                findings(
                    "data/scoreboard.json",
                    b'{"url":"https://github.com/helius-labs/helius-sdk/blob/'
                    + b"a" * 40
                    + b'/src/index.ts","testNet":"192.0.2.1"}',
                )
            ),
            [],
        )
        self.assertEqual(
            list(findings("compat/callers/.npmrc", b"legacy-peer-deps=true\nignore-scripts=true\n")),
            [],
        )

    def test_gzip_contents_metadata_and_bounds(self):
        clean_gz = _make_gzip(b"slot,bytes\n100,256\n")
        self.assertEqual(list(findings("replay/clean.csv.gz", clean_gz)), [])

        meta_gz = _make_gzip(b"slot,bytes\n100,256\n", filename=b"secret-local-export.csv")
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            code = check([("replay/meta.csv.gz", meta_gz)])
        self.assertEqual(code, 1)
        self.assertIn("archive metadata", stream.getvalue())
        self.assertNotIn("secret-local-export", stream.getvalue())

        comment_gz = _make_gzip(b"ok\n", comment=b"private-operator-comment")
        self.assertIn("archive metadata", list(findings("replay/comment.csv.gz", comment_gz)))

        secret_payload = b"url=https://" + b"mainnet.helius-rpc.com/?api-key=" + b"z" * 24
        secret_gz = _make_gzip(secret_payload)
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            code = check([("replay/leaked.csv.gz", secret_gz)])
        self.assertEqual(code, 1)
        self.assertIn("rpc credential url", stream.getvalue())
        self.assertNotIn("z" * 24, stream.getvalue())

        # Multi-member gzip hiding a leak in the second member must be caught.
        multi_gz = _make_gzip(b"clean\n") + _make_gzip(b"/Users/" + b"operator/private/")
        self.assertIn("local path", list(findings("replay/multi.csv.gz", multi_gz)))

        # Corrupt gzip must fail closed.
        self.assertIn("invalid archive", list(findings("replay/broken.csv.gz", b"\x1f\x8b\x08\x00not-valid")))

        # Oversized decompressed payload must fail closed within the byte budget.
        with mock.patch.object(check_public, "MAX_GZIP_BYTES", 1024):
            bomb_gz = _make_gzip(b"0" * 4096)
            self.assertIn("oversized archive", list(findings("replay/large.csv.gz", bomb_gz)))

    def test_bounded_input_reads_for_exported_and_staged_files(self):
        with tempfile.TemporaryDirectory() as d:
            big = Path(d) / "oversized.bin"
            big.write_bytes(b"a" * 4096)

            # Oversized exported file is rejected without reading the full file.
            with mock.patch.object(check_public, "MAX_FILE_BYTES", 1024):
                with mock.patch.object(Path, "open", side_effect=AssertionError("should not read")):
                    items = list(exported(big))
                self.assertEqual(items, [("oversized.bin", None)])
                stream = io.StringIO()
                with contextlib.redirect_stderr(stream):
                    self.assertEqual(check(items, True), 1)
                self.assertIn("oversized file", stream.getvalue())
                self.assertNotIn("oversized.bin", stream.getvalue())

                # Even if stat reports a small size, handle.read is bounded to max_bytes + 1.
                read_sizes = []
                real_open = Path.open

                class CountingReader:
                    def __init__(self, inner):
                        self._inner = inner

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        return self._inner.__exit__(*args)

                    def read(self, size=-1):
                        read_sizes.append(size)
                        return self._inner.read(size)

                fake_stat = mock.Mock(st_size=512)
                with (
                    mock.patch.object(Path, "stat", return_value=fake_stat),
                    mock.patch.object(
                        Path,
                        "open",
                        lambda self_p, mode="r", *a, **kw: CountingReader(
                            real_open(self_p, mode, *a, **kw)
                        ),
                    ),
                ):
                    self.assertIsNone(check_public._read_bounded_file(big, max_bytes=1024))
                self.assertEqual(read_sizes, [1025])

        # Oversized staged Git blob is drained in bounded chunks and yields None.
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            subprocess.run(["git", "init", "-q"], cwd=d, env=env, check=True)
            big = Path(d) / "blob.bin"
            big.write_bytes(b"b" * 4096)
            subprocess.run(["git", "add", "blob.bin"], cwd=d, env=env, check=True)
            staged_reads = []
            real_popen = subprocess.Popen

            class SpyStdout:
                def __init__(self, inner):
                    self._inner = inner

                def readline(self, *args, **kwargs):
                    return self._inner.readline(*args, **kwargs)

                def read(self, size=-1):
                    data = self._inner.read(size)
                    staged_reads.append((size, len(data)))
                    return data

                def __getattr__(self, name):
                    return getattr(self._inner, name)

            def spy_popen(cmd, *args, **kwargs):
                proc = real_popen(cmd, *args, **kwargs)
                if "cat-file" in cmd:
                    proc.stdout = SpyStdout(proc.stdout)
                return proc

            prev = os.getcwd()
            try:
                os.chdir(d)
                with (
                    mock.patch.object(check_public, "MAX_FILE_BYTES", 1024),
                    mock.patch.object(check_public, "READ_CHUNK_BYTES", 256),
                    mock.patch.object(check_public.subprocess, "Popen", spy_popen),
                ):
                    items = list(staged())
                self.assertEqual(items, [("blob.bin", None)])
                self.assertIn("oversized file", list(findings("blob.bin", None)))
                # Last read is the 1-byte trailing newline; preceding reads drain the 4096-byte blob.
                self.assertEqual(staged_reads[-1], (1, 1))
                payload_reads = staged_reads[:-1]
                self.assertTrue(payload_reads)
                self.assertTrue(all(0 < req <= 256 for req, _ in payload_reads))
                self.assertEqual(sum(got for _, got in payload_reads), 4096)
            finally:
                os.chdir(prev)

    def test_image_metadata_detection(self):
        clean_png = _make_png([(b"IHDR", b"\x00" * 13), (b"IEND", b"")])
        self.assertEqual(list(findings("public/clean.png", clean_png)), [])
        dirty_png = _make_png([(b"IHDR", b"\x00" * 13), (b"tEXt", b"Author\x00PrivateName"), (b"IEND", b"")])
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            code = check([("public/dirty.png", dirty_png)])
        self.assertEqual(code, 1)
        self.assertIn("image metadata", stream.getvalue())
        self.assertNotIn("PrivateName", stream.getvalue())

        clean_webp = _make_webp([(b"VP8 ", b"\x00" * 8)])
        self.assertEqual(list(findings("public/clean.webp", clean_webp)), [])
        dirty_webp = _make_webp([(b"VP8 ", b"\x00" * 8), (b"EXIF", b"Exif\x00\x00data")])
        self.assertIn("image metadata", list(findings("public/dirty.webp", dirty_webp)))

        dirty_jpg = b"\xff\xd8\xff\xfe\x00\x0aComment!\xff\xd9"
        self.assertIn("image metadata", list(findings("public/dirty.jpg", dirty_jpg)))

        dirty_svg = b'<svg xmlns="http://www.w3.org/2000/svg"><metadata>author</metadata></svg>'
        self.assertIn("image metadata", list(findings("public/dirty.svg", dirty_svg)))

    def test_no_paths_or_values_in_errors(self):
        stream = io.StringIO()
        marker = "synthetic" * 5
        with contextlib.redirect_stderr(stream):
            code = check([(marker + ".json", ("?api-key=" + marker).encode())])
        self.assertEqual(code, 1)
        self.assertIn("provider credential", stream.getvalue())
        self.assertNotIn(marker, stream.getvalue())

    def test_index_is_authoritative(self):
        script = Path(__file__).resolve().parents[1] / "scripts/check_public.py"
        with tempfile.TemporaryDirectory() as d:
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}

            def run(*cmd):
                return subprocess.run(cmd, check=False, cwd=d, capture_output=True, env=env)

            run("git", "init", "-q").check_returncode()
            p = Path(d) / "notes.txt"
            p.write_text("HELIUS_API_KEY=" + "synthetic" * 5)
            run("git", "add", "notes.txt").check_returncode()
            p.write_text("public")
            blocked = run(sys.executable, str(script))
            self.assertEqual(blocked.returncode, 1)
            self.assertNotIn(b"synthetic", blocked.stderr)
            run("git", "add", "notes.txt").check_returncode()
            run(sys.executable, str(script)).check_returncode()

    def test_scheduled_refresh_checks_artifact_and_bot_commit_before_publication(self):
        workflow = (
            Path(__file__).resolve().parents[1] / ".github/workflows/rescan.yml"
        ).read_text()
        self.assertLess(
            workflow.index('scripts/check_public.py --export "$RUNNER_TEMP/rescan"'),
            workflow.index("uses: actions/upload-artifact"),
        )
        self.assertLess(
            workflow.index('scripts/check_public.py --export "$RUNNER_TEMP/report.md"'),
            workflow.index('>> "$GITHUB_STEP_SUMMARY"'),
        )
        self.assertLess(
            workflow.index(
                "python3 scripts/check_public.py\n", workflow.index("git add --")
            ),
            workflow.index("commit --quiet"),
        )

    def test_deployment_and_git_exclude_local_file_classes(self):
        root = Path(__file__).resolve().parents[1]
        vercel_rules = (root / ".vercelignore").read_text().splitlines()
        git_rules = (root / ".gitignore").read_text().splitlines()
        for pattern in [
            *PRIVATE,
            *("*" + ext for ext in SUFFIX),
            *(name + "/" for name in LOCAL),
            ".env*",
        ]:
            self.assertIn(pattern, vercel_rules)
            self.assertIn("**/" + pattern, vercel_rules)
        for name in LOCAL:
            self.assertIn(name + "/", git_rules)


    def test_research_tip_preserves_notice_and_excludes_site_application(self):
        root = Path(__file__).resolve().parents[1]
        self.assertIn("relicense third-party brand logos", (root / "NOTICE").read_text())
        self.assertIn("[MIT License](LICENSE)", (root / "README.md").read_text())
        for path in ("app", "next.config.ts", "vercel.json", "playwright.config.ts"):
            self.assertFalse((root / path).exists(), path)
