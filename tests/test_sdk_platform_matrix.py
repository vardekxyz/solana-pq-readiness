import base64
import hashlib
import json
import re
import tempfile
import unittest
from pathlib import Path

from scripts import verify_solnet_txv2

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = ("macos", "linux", "windows", "browser", "mobile")
CAPABILITIES = (
    "decode",
    "serialize",
    "address_derivation",
    "keygen",
    "sign",
    "verify",
    "mixed_signers",
    "edgenet_finalization",
)
VALID_STATUSES = {
    "tested_pass",
    "tested_fail",
    "tested_blocked",
    "upstream_reported",
    "documented_unsupported",
    "untested",
    "na",
}
PINNED_SOLNET_SHA = "545c32b4169cc24226dd87157db887cf9e2a6e05"


class SdkPlatformMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = json.loads((ROOT / "data/sdk-platform-matrix.json").read_text())
        cls.receipt = json.loads((ROOT / "data/solnet-txv2-receipt.json").read_text())
        cls.wires = json.loads((ROOT / "compat/wires.json").read_text())
        cls.pq_vectors = json.loads((ROOT / "compat/pq-vectors.json").read_text())
        cls.scoreboard = json.loads((ROOT / "data/scoreboard.json").read_text())

    def test_matrix_covers_all_required_platforms_capabilities_and_statuses(self):
        self.assertEqual(self.matrix["schemaVersion"], 1)
        self.assertEqual(
            tuple(p["id"] for p in self.matrix["platforms"]),
            PLATFORMS,
        )
        self.assertEqual(
            tuple(c["id"] for c in self.matrix["capabilities"]),
            CAPABILITIES,
        )
        self.assertEqual(set(self.matrix["statuses"]), VALID_STATUSES)
        self.assertGreaterEqual(len(self.matrix["entries"]), 10)

        seen = set()
        for entry in self.matrix["entries"]:
            self.assertNotIn(entry["id"], seen)
            seen.add(entry["id"])
            self.assertIn(entry["channel"], {"source", "experimental", "release"})
            if entry["channel"] == "source":
                self.assertRegex(entry["revision"], r"^[0-9a-f]{40}$")
            for plat in PLATFORMS:
                self.assertIn(plat, entry["platforms"])
                caps = entry["platforms"][plat]["capabilities"]
                for cap in CAPABILITIES:
                    self.assertIn(cap, caps)
                    self.assertIn(caps[cap]["status"], VALID_STATUSES)
                    self.assertTrue(caps[cap]["note"].strip())

    def test_solnet_source_and_nuget_release_are_separated_without_score_override(self):
        solnet_entries = [
            e for e in self.matrix["entries"] if e["repo"] == "bmresearch/Solnet"
        ]
        by_channel = {e["channel"]: e for e in solnet_entries}
        self.assertEqual(set(by_channel), {"source", "release"})

        source_entry = by_channel["source"]
        release_entry = by_channel["release"]
        self.assertEqual(source_entry["revision"], PINNED_SOLNET_SHA)
        self.assertEqual(release_entry["revision"], "10.0.0")

        # Linux OpenSSL 3.5+ passes all offline capabilities; Edgenet finalization is upstream_reported
        linux_caps = source_entry["platforms"]["linux"]["capabilities"]
        for cap in (
            "decode",
            "serialize",
            "address_derivation",
            "keygen",
            "sign",
            "verify",
            "mixed_signers",
        ):
            self.assertEqual(linux_caps[cap]["status"], "tested_pass")
        self.assertEqual(
            linux_caps["edgenet_finalization"]["status"], "upstream_reported"
        )

        # macOS decode/serialize/address derivation pass; native ML-DSA ops are tested_blocked
        macos_caps = source_entry["platforms"]["macos"]["capabilities"]
        for cap in ("decode", "serialize", "address_derivation"):
            self.assertEqual(macos_caps[cap]["status"], "tested_pass")
        for cap in ("keygen", "sign", "verify", "mixed_signers"):
            self.assertEqual(macos_caps[cap]["status"], "tested_blocked")

        # Browser and mobile document native ML-DSA unsupported per Microsoft docs
        for plat in ("browser", "mobile"):
            for cap in ("keygen", "sign", "verify", "mixed_signers"):
                self.assertEqual(
                    source_entry["platforms"][plat]["capabilities"][cap]["status"],
                    "documented_unsupported",
                )

        # NuGet 10.0.0 fails TxV2 decode/serialize on both macOS and Linux
        for plat in ("macos", "linux"):
            self.assertEqual(
                release_entry["platforms"][plat]["capabilities"]["decode"]["status"],
                "tested_fail",
            )
            self.assertEqual(
                release_entry["platforms"][plat]["capabilities"]["serialize"]["status"],
                "tested_fail",
            )

        # Published scoreboard score for bmresearch/Solnet remains untouched (30/100 FAILED on 10.0.0)
        solnet_row = next(
            r for r in self.scoreboard["repos"] if r["repo"] == "bmresearch/Solnet"
        )
        self.assertEqual(solnet_row["score"], 30)
        self.assertEqual(solnet_row["runtime_status"], "FAILED")
        self.assertEqual(solnet_row["runtime_evidence"]["version"], "10.0.0")

    def test_solnet_receipt_matches_exact_wires_and_pq_vector_digests(self):
        self.assertEqual(self.receipt["schemaVersion"], 1)
        self.assertEqual(self.receipt["pinnedCommit"], PINNED_SOLNET_SHA)
        self.assertEqual(self.receipt["nugetReleaseCompared"]["version"], "10.0.0")

        expected_wires_sha = hashlib.sha256(
            (ROOT / "compat/wires.json").read_bytes()
        ).hexdigest()
        expected_pq_sha = hashlib.sha256(
            (ROOT / "compat/pq-vectors.json").read_bytes()
        ).hexdigest()
        self.assertEqual(
            self.receipt["harness"]["inputDigests"]["compat/wires.json"],
            expected_wires_sha,
        )
        self.assertEqual(
            self.receipt["harness"]["inputDigests"]["compat/pq-vectors.json"],
            expected_pq_sha,
        )

        expected_v2 = {}
        for w in self.wires:
            if w["format"] == "v2":
                raw = base64.b64decode(w["wire"])
                expected_v2[w["transaction"]] = (
                    len(raw),
                    hashlib.sha256(raw).hexdigest(),
                )
        self.assertEqual(len(expected_v2), 4)

        envs = {e["id"]: e for e in self.receipt["environments"]}
        self.assertEqual(
            set(envs),
            {
                "linux-alpine-openssl35",
                "linux-ubuntu2404-openssl30",
                "macos-arm64-net11",
            },
        )

        # Alpine OpenSSL 3.5.10: full pass on 4/4 Edgenet V2 fixtures and 6/6 PQ vectors
        alpine = envs["linux-alpine-openssl35"]
        self.assertTrue(alpine["runtime"]["mldsaIsSupported"])
        self.assertEqual(alpine["sourceSummary"]["v2DecodeExact"], 4)
        self.assertEqual(alpine["sourceSummary"]["v2ReserializeExact"], 4)
        self.assertEqual(alpine["sourceSummary"]["v2AddressDerivedAll"], 4)
        self.assertEqual(alpine["sourceSummary"]["v2VerifyPassed"], 4)
        self.assertEqual(alpine["sourceSummary"]["v2VerifyBlocked"], 0)
        self.assertEqual(alpine["sourceSummary"]["pqVectorsMatchedExpectation"], 6)
        self.assertEqual(alpine["nugetComparison"]["summary"]["v2Rejected"], 4)

        # Ubuntu 24.04 OpenSSL 3.0.13 and macOS: decode+reserialize+address pass, verify blocked
        for env_id in ("linux-ubuntu2404-openssl30", "macos-arm64-net11"):
            env = envs[env_id]
            self.assertFalse(env["runtime"]["mldsaIsSupported"])
            self.assertEqual(env["sourceSummary"]["v2DecodeExact"], 4)
            self.assertEqual(env["sourceSummary"]["v2ReserializeExact"], 4)
            self.assertEqual(env["sourceSummary"]["v2AddressDerivedAll"], 4)
            self.assertEqual(env["sourceSummary"]["v2VerifyPassed"], 0)
            self.assertEqual(env["sourceSummary"]["v2VerifyBlocked"], 4)

        # Verify every V2 fixture byte length and SHA-256 matches compat/wires.json
        for env in envs.values():
            v2_rows = [f for f in env["sourceFixtures"] if f["format"] == "v2"]
            self.assertEqual(len(v2_rows), 4)
            for row in v2_rows:
                exp_len, exp_sha = expected_v2[row["transaction"]]
                self.assertEqual(row["bytes"], exp_len)
                self.assertEqual(row["wireSha256"], exp_sha)
                self.assertEqual(row["reserializedSha256"], exp_sha)
                self.assertEqual(row["reserializeStatus"], "exact_match")
                self.assertTrue(
                    row["decodedFields"]["allMlDsaAddressesMatchAccountKeys"]
                )

    def test_verify_solnet_helper_strips_credentials_and_parses_noisy_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = verify_solnet_txv2.clean_env(Path(tmp))
            self.assertNotIn("GITHUB_TOKEN", env)
            self.assertNotIn("GH_TOKEN", env)
            self.assertNotIn("SSH_AUTH_SOCK", env)
            self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/dev/null")
            self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
            self.assertEqual(env["DOTNET_CLI_TELEMETRY_OPTOUT"], "1")

        parsed = verify_solnet_txv2.extract_json_object(
            'stray { not json }\nsome stray stdout line\n{"mode": "source", "ok": true}\n'
        )
        self.assertEqual(parsed, {"mode": "source", "ok": True})
        self.assertEqual(
            verify_solnet_txv2.validate_commit(PINNED_SOLNET_SHA.upper()),
            PINNED_SOLNET_SHA,
        )
        self.assertEqual(
            verify_solnet_txv2.validate_target_framework("net10.0"),
            "net10.0",
        )
        with self.assertRaises(ValueError):
            verify_solnet_txv2.validate_target_framework("net10.0</TargetFramework>")

    def test_non_solnet_entries_match_solpq_boundaries_and_reader_scope(self):
        by_id = {e["id"]: e for e in self.matrix["entries"]}
        kit = by_id["kit-experimental-8.7.0"]["platforms"]["linux"]["capabilities"]
        self.assertEqual(kit["decode"]["status"], "tested_pass")
        self.assertEqual(kit["serialize"]["status"], "tested_pass")
        self.assertIn("0/3 at 12,288 B", kit["serialize"]["note"])
        for cap in ("address_derivation", "keygen", "sign", "verify", "edgenet_finalization"):
            self.assertEqual(kit[cap]["status"], "untested")

        web3 = by_id["web3js-experimental-4.0.0"]["platforms"]["linux"]["capabilities"]
        self.assertIn("0/3 at 12,288 B", web3["serialize"]["note"])

        agave = by_id["agave-sdk-source-c166a83a"]["platforms"]["linux"]["capabilities"]
        self.assertEqual(agave["decode"]["status"], "tested_pass")
        self.assertEqual(agave["serialize"]["status"], "na")


if __name__ == "__main__":
    unittest.main()
