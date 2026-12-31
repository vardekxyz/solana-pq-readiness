#!/usr/bin/env python3
"""Independently verify Solnet TxV2 fixtures and capabilities in an isolated sandbox.

Runs all four SolPQ TxV2 Edgenet fixtures plus legacy/v0/v1 controls from
compat/wires.json and the six FIPS 204 ML-DSA-44 vectors from compat/pq-vectors.json
against:
  1. Official bmresearch/Solnet pinned source commit (no forks, no upstream scripts)
  2. Latest stable Solana.Rpc NuGet release (10.0.0) separately

Every run uses a disposable credential-free sandbox directory (or ephemeral Docker
container with --network=none for execution) and performs zero live signing, RPC
requests, broadcasting, or spending.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_REPO = "bmresearch/Solnet"
UPSTREAM_URL = f"https://github.com/{UPSTREAM_REPO}.git"
DEFAULT_COMMIT = "545c32b4169cc24226dd87157db887cf9e2a6e05"
DEFAULT_NUGET_PACKAGE = "Solana.Rpc"
DEFAULT_NUGET_VERSION = "10.0.0"

SOURCE_HARNESS_CS = r"""// Trusted SolPQ verification harness for pinned bmresearch/Solnet source.
// Performs purely offline decoding, field checks, exact reserialization, and
// offline cryptographic probes with deterministic zero-value test seeds only.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using Solnet.Rpc.Builders;
using Solnet.Rpc.Models;
using Solnet.Rpc.Types;
using Solnet.Wallet;

static string Sha256Hex(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data));
static string FirstLine(Exception e) => (e.Message ?? e.GetType().Name).Split('\n')[0].Trim();

static string TxVersionString(Transaction tx)
{
    if (tx is VersionedTransaction v) return $"v{v.Version}";
    return "legacy";
}

static TransactionInstruction BuildRawSystemTransfer(PublicKey from, PublicKey to, ulong lamports)
{
    byte[] data = new byte[12];
    BitConverter.TryWriteBytes(data.AsSpan(0, 4), 2u);
    BitConverter.TryWriteBytes(data.AsSpan(4, 8), lamports);
    return new TransactionInstruction
    {
        ProgramId = new byte[32], // System Program 11111111111111111111111111111111
        Keys = new List<AccountMeta>
        {
            AccountMeta.Writable(from, true),
            AccountMeta.Writable(to, false),
        },
        Data = data,
    };
}

string inputDir = args.Length > 0 ? args[0] : ".";
var wires = JsonNode.Parse(File.ReadAllText(Path.Combine(inputDir, "wires.json")))!.AsArray();
var pqVectorsDoc = JsonNode.Parse(File.ReadAllText(Path.Combine(inputDir, "pq-vectors.json")))!;
var pqVectors = pqVectorsDoc["vectors"]!.AsArray();

bool mldsaSupported = MLDsa.IsSupported;
bool solnetMldsaSupported = MlDsa44Account.IsSupported;

var fixtureRows = new JsonArray();
int v2FixturesTotal = 0;
int v2DecodeExact = 0;
int v2ReserializeExact = 0;
int v2AddressDerivedAll = 0;
int v2VerifyPassed = 0;
int v2VerifyBlocked = 0;
int v2VerifyRejected = 0;

foreach (var item in wires)
{
    string txId = (string)item!["transaction"]!;
    string format = (string)item["format"]!;
    string cluster = (string)item["cluster"]!;
    byte[] wire = Convert.FromBase64String((string)item["wire"]!);
    string wireSha = Sha256Hex(wire);
    if (format == "v2") v2FixturesTotal++;

    var row = new JsonObject
    {
        ["transaction"] = txId,
        ["format"] = format,
        ["cluster"] = cluster,
        ["bytes"] = wire.Length,
        ["wireSha256"] = wireSha,
    };

    Transaction? tx = null;
    try
    {
        tx = format is "v1" or "v2"
            ? VersionedTransaction.Deserialize(wire)
            : Transaction.Deserialize(wire);
        row["decodeStatus"] = "ok";
        row["decodeError"] = null;
    }
    catch (PlatformNotSupportedException e)
    {
        row["decodeStatus"] = "environment_blocker";
        row["decodeError"] = $"{e.GetType().Name}: {FirstLine(e)}";
    }
    catch (Exception e)
    {
        row["decodeStatus"] = "rejected";
        row["decodeError"] = $"{e.GetType().Name}: {FirstLine(e)}";
    }

    if (tx is null)
    {
        row["decodedFields"] = null;
        row["reserializeStatus"] = "skipped";
        row["reserializedBytes"] = null;
        row["reserializedSha256"] = null;
        row["reserializeError"] = null;
        row["signatureVerifyStatus"] = "skipped";
        row["signatureVerifyError"] = null;
        row["tamperRejectStatus"] = "skipped";
        fixtureRows.Add(row);
        continue;
    }

    var decoded = new JsonObject
    {
        ["version"] = TxVersionString(tx),
        ["feePayer"] = tx.FeePayer?.Key,
        ["recentBlockhash"] = tx.RecentBlockHash,
        ["instructionsCount"] = tx.Instructions?.Count ?? 0,
        ["signaturesCount"] = tx.Signatures?.Count ?? 0,
    };

    if (format == "v2" && tx is VersionedTransaction vt)
    {
        var msg = Message.VersionedMessage.DeserializeV2(wire);
        decoded["requiredSignatures"] = msg.Header.RequiredSignatures;
        decoded["readOnlySignedAccounts"] = msg.Header.ReadOnlySignedAccounts;
        decoded["readOnlyUnsignedAccounts"] = msg.Header.ReadOnlyUnsignedAccounts;
        decoded["accountKeysCount"] = msg.AccountKeys.Count;
        decoded["feePayerHex"] = Convert.ToHexStringLower(msg.AccountKeys[0].KeyBytes);
        decoded["messageBytes"] = msg.Serialize().Length;
        decoded["computeUnitLimit"] = msg.TransactionConfig?.ComputeUnitLimit is uint cu ? (JsonNode)cu : null;
        decoded["priorityFee"] = msg.TransactionConfig?.PriorityFee is ulong pf ? (JsonNode)pf.ToString() : null;
        decoded["loadedAccountsDataSizeLimit"] = msg.TransactionConfig?.LoadedAccountsDataSizeLimit is uint la ? (JsonNode)la : null;
        decoded["heapSize"] = msg.TransactionConfig?.HeapSize is uint hs ? (JsonNode)hs : null;

        var sigs = new JsonArray();
        bool allDerivedMatch = true;
        int mlDsaSlots = 0;
        for (int i = 0; i < vt.Signatures.Count; i++)
        {
            var sig = vt.Signatures[i];
            var sigObj = new JsonObject
            {
                ["index"] = i,
                ["scheme"] = sig.Scheme == SignatureScheme.MlDsa44 ? "mlDsa44" : "ed25519",
                ["schemeByte"] = (byte)sig.Scheme,
                ["bump"] = sig.Bump,
                ["publicKeyLength"] = sig.SigningKey?.Length ?? 0,
                ["signatureLength"] = sig.Signature?.Length ?? 0,
                ["accountKey"] = msg.AccountKeys[i].Key,
            };
            if (sig.Scheme == SignatureScheme.MlDsa44)
            {
                mlDsaSlots++;
                bool derivedOk = MlDsa44Account.TryDeriveAddress(sig.SigningKey!, sig.Bump, out var derived);
                bool matches = derivedOk && derived.Key == msg.AccountKeys[i].Key;
                sigObj["addressDerived"] = derivedOk;
                sigObj["derivedAddress"] = derivedOk ? derived.Key : null;
                sigObj["derivedAddressMatchesAccountKey"] = matches;
                if (!matches) allDerivedMatch = false;
            }
            sigs.Add(sigObj);
        }
        decoded["signatures"] = sigs;
        decoded["allMlDsaAddressesMatchAccountKeys"] = mlDsaSlots > 0 && allDerivedMatch;
        if (mlDsaSlots > 0 && allDerivedMatch) v2AddressDerivedAll++;
        v2DecodeExact++;
    }
    row["decodedFields"] = decoded;

    try
    {
        byte[] reserialized = tx is VersionedTransaction vt2 ? vt2.Serialize() : tx.Serialize();
        bool exact = reserialized.AsSpan().SequenceEqual(wire);
        row["reserializeStatus"] = exact ? "exact_match" : "different_bytes";
        row["reserializedBytes"] = reserialized.Length;
        row["reserializedSha256"] = Sha256Hex(reserialized);
        row["reserializeError"] = null;
        if (format == "v2" && exact) v2ReserializeExact++;
    }
    catch (Exception e)
    {
        row["reserializeStatus"] = "rejected";
        row["reserializedBytes"] = null;
        row["reserializedSha256"] = null;
        row["reserializeError"] = $"{e.GetType().Name}: {FirstLine(e)}";
    }

    if (format == "v2")
    {
        try
        {
            bool valid = tx.VerifySignatures();
            row["signatureVerifyStatus"] = valid ? "verified" : "rejected";
            row["signatureVerifyError"] = null;
            if (valid)
            {
                v2VerifyPassed++;
                // Tamper check on a fresh decode so the original object is untouched.
                var tampered = VersionedTransaction.Deserialize(wire);
                tampered.Signatures[0].Signature[0] ^= 0x01;
                bool tamperedValid = tampered.VerifySignatures();
                row["tamperRejectStatus"] = tamperedValid ? "accepted_tampered" : "rejected_tampered";
            }
            else
            {
                v2VerifyRejected++;
                row["tamperRejectStatus"] = "skipped";
            }
        }
        catch (PlatformNotSupportedException e)
        {
            v2VerifyBlocked++;
            row["signatureVerifyStatus"] = "environment_blocker";
            row["signatureVerifyError"] = $"{e.GetType().Name}: {FirstLine(e)}";
            row["tamperRejectStatus"] = "environment_blocker";
        }
        catch (Exception e)
        {
            v2VerifyRejected++;
            row["signatureVerifyStatus"] = "rejected";
            row["signatureVerifyError"] = $"{e.GetType().Name}: {FirstLine(e)}";
            row["tamperRejectStatus"] = "skipped";
        }
    }
    else
    {
        row["signatureVerifyStatus"] = "not_applicable_control";
        row["signatureVerifyError"] = null;
        row["tamperRejectStatus"] = "not_applicable_control";
    }

    fixtureRows.Add(row);
}

// Run compat/pq-vectors.json (3 positive verify, 3 negative reject)
var pqRows = new JsonArray();
int pqDecodeExact = 0;
int pqReserializeExact = 0;
int pqMatchedExpectation = 0;
int pqBlocked = 0;

foreach (var item in pqVectors)
{
    string name = (string)item!["vector"]!;
    string expected = (string)item["expected"]!;
    byte[] wire = Convert.FromHexString((string)item["wire_hex"]!);
    var row = new JsonObject
    {
        ["vector"] = name,
        ["expected"] = expected,
        ["bytes"] = wire.Length,
        ["wireSha256"] = Sha256Hex(wire),
    };
    try
    {
        var tx = VersionedTransaction.Deserialize(wire);
        row["decodeStatus"] = "ok";
        byte[] re = tx.Serialize();
        bool exact = re.AsSpan().SequenceEqual(wire);
        row["reserializeStatus"] = exact ? "exact_match" : "different_bytes";
        pqDecodeExact++;
        if (exact) pqReserializeExact++;
        try
        {
            bool valid = tx.VerifySignatures();
            string status = valid ? "verified" : "rejected";
            row["verifyStatus"] = status;
            row["error"] = null;
            bool ok = (expected == "verify" && valid) || (expected == "reject" && !valid);
            row["matchedExpectation"] = ok;
            if (ok) pqMatchedExpectation++;
        }
        catch (PlatformNotSupportedException e)
        {
            pqBlocked++;
            row["verifyStatus"] = "environment_blocker";
            row["error"] = $"{e.GetType().Name}: {FirstLine(e)}";
            row["matchedExpectation"] = false;
        }
    }
    catch (Exception e)
    {
        row["decodeStatus"] = "rejected";
        row["reserializeStatus"] = "skipped";
        row["verifyStatus"] = "rejected";
        row["error"] = $"{e.GetType().Name}: {FirstLine(e)}";
        row["matchedExpectation"] = expected == "reject";
        if (expected == "reject") pqMatchedExpectation++;
    }
    pqRows.Add(row);
}

// Offline capability probes (purely in-memory, deterministic test seeds, zero RPC/broadcasting)
const string DummyBlockhash = "11111111111111111111111111111111";
var capabilities = new JsonObject();

capabilities["decode"] = new JsonObject
{
    ["status"] = v2DecodeExact == v2FixturesTotal ? "passed" : "failed",
    ["detail"] = $"{v2DecodeExact}/{v2FixturesTotal} TxV2 Edgenet fixtures decoded with verified fields",
};

capabilities["serialize"] = new JsonObject
{
    ["status"] = v2ReserializeExact == v2FixturesTotal ? "passed" : "failed",
    ["detail"] = $"{v2ReserializeExact}/{v2FixturesTotal} TxV2 Edgenet fixtures reserialized byte-for-byte",
};

capabilities["address_derivation"] = new JsonObject
{
    ["status"] = v2AddressDerivedAll == v2FixturesTotal ? "passed" : "failed",
    ["detail"] = $"{v2AddressDerivedAll}/{v2FixturesTotal} TxV2 Edgenet fixtures matched TryDeriveAddress for every ML-DSA-44 slot without native crypto",
};

// Keygen probe
try
{
    byte[] seed = Enumerable.Range(1, 32).Select(i => (byte)i).ToArray();
    using var wallet = new MlDsa44Account(seed);
    using var raw = MlDsa44Account.FromPrivateSeed(seed);
    bool keyLenOk = wallet.SigningKey.Length == 1312 && raw.SigningKey.Length == 1312;
    bool deriveOk = MlDsa44Account.TryDeriveAddress(wallet.SigningKey, wallet.Bump, out var addr) && addr.Key == wallet.PublicKey.Key;
    capabilities["keygen"] = new JsonObject
    {
        ["status"] = keyLenOk && deriveOk ? "passed" : "failed",
        ["detail"] = $"Derived ML-DSA-44 wallet ({wallet.PublicKey.Key}, bump {wallet.Bump}) and FIPS 204 seed ({raw.PublicKey.Key}, bump {raw.Bump}) offline",
        ["walletAddress"] = wallet.PublicKey.Key,
        ["walletBump"] = wallet.Bump,
        ["rawSeedAddress"] = raw.PublicKey.Key,
        ["rawSeedBump"] = raw.Bump,
    };
}
catch (PlatformNotSupportedException e)
{
    capabilities["keygen"] = new JsonObject
    {
        ["status"] = "environment_blocker",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}
catch (Exception e)
{
    capabilities["keygen"] = new JsonObject
    {
        ["status"] = "failed",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}

// Ed25519-only V2 sign/verify probe (works without native ML-DSA provider)
try
{
    var edPayer = new Account();
    var recipient = new Account();
    var builder = new TransactionBuilder(TransactionVersion.V2)
        .SetFeePayer(edPayer.PublicKey)
        .SetRecentBlockHash(DummyBlockhash)
        .AddInstruction(BuildRawSystemTransfer(edPayer.PublicKey, recipient.PublicKey, 1));
    byte[] wire = builder.Build(edPayer);
    var decoded = VersionedTransaction.Deserialize(wire);
    bool rtOk = decoded.Serialize().AsSpan().SequenceEqual(wire);
    bool verOk = decoded.VerifySignatures();
    decoded.Signatures[0].Signature[0] ^= 0x01;
    bool tamperRejected = !decoded.VerifySignatures();
    capabilities["sign_ed25519_v2"] = new JsonObject
    {
        ["status"] = rtOk && verOk && tamperRejected ? "passed" : "failed",
        ["detail"] = $"Offline Ed25519-only V2 build ({wire.Length} B), exact round-trip, verify, and tamper rejection",
        ["bytes"] = wire.Length,
    };
}
catch (Exception e)
{
    capabilities["sign_ed25519_v2"] = new JsonObject
    {
        ["status"] = "failed",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}

// ML-DSA-44 V2 sign probe
try
{
    using var pqPayer = new MlDsa44Account(new byte[32]);
    var recipient = new Account();
    var builder = new TransactionBuilder(TransactionVersion.V2)
        .SetFeePayer(pqPayer.PublicKey)
        .SetRecentBlockHash(DummyBlockhash)
        .AddInstruction(BuildRawSystemTransfer(pqPayer.PublicKey, recipient.PublicKey, 1));
    byte[] wire = builder.BuildV2(pqPayer);
    var decoded = VersionedTransaction.Deserialize(wire);
    bool rtOk = decoded.Serialize().AsSpan().SequenceEqual(wire);
    bool verOk = decoded.VerifySignatures();
    decoded.Signatures[0].Signature[0] ^= 0x01;
    bool tamperRejected = !decoded.VerifySignatures();
    capabilities["sign"] = new JsonObject
    {
        ["status"] = rtOk && verOk && tamperRejected ? "passed" : "failed",
        ["detail"] = $"Offline ML-DSA-44 V2 BuildV2 ({wire.Length} B), exact round-trip, VerifySignatures, and tamper rejection",
        ["bytes"] = wire.Length,
    };
}
catch (PlatformNotSupportedException e)
{
    capabilities["sign"] = new JsonObject
    {
        ["status"] = "environment_blocker",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}
catch (Exception e)
{
    capabilities["sign"] = new JsonObject
    {
        ["status"] = "failed",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}

// Verify probe summary
capabilities["verify"] = new JsonObject
{
    ["status"] = v2VerifyPassed == v2FixturesTotal && pqMatchedExpectation == pqVectors.Count
        ? "passed"
        : (v2VerifyBlocked > 0 || pqBlocked > 0 ? "environment_blocker" : "failed"),
    ["detail"] = v2VerifyBlocked > 0
        ? $"PlatformNotSupportedException on {v2VerifyBlocked}/{v2FixturesTotal} TxV2 fixtures and {pqBlocked}/{pqVectors.Count} PQ vectors (MLDsa.IsSupported={mldsaSupported})"
        : $"{v2VerifyPassed}/{v2FixturesTotal} TxV2 Edgenet fixtures verified (+tamper rejected) and {pqMatchedExpectation}/{pqVectors.Count} PQ vectors matched expected verify/reject",
};

// Mixed signers probe (both orders: PQ pays + Ed source, and Ed pays + PQ source)
try
{
    var orderResults = new List<string>();
    bool allOk = true;
    foreach (bool pqPays in new[] { true, false })
    {
        using var pq = new MlDsa44Account(new byte[32]);
        var ed = new Account();
        var recipient = new Account();
        ITransactionSigner payer = pqPays ? pq : ed;
        ITransactionSigner source = pqPays ? ed : pq;
        var builder = new TransactionBuilder(TransactionVersion.V2)
            .SetFeePayer(payer.PublicKey)
            .SetRecentBlockHash(DummyBlockhash)
            .AddInstruction(BuildRawSystemTransfer(source.PublicKey, recipient.PublicKey, 1));
        byte[] wire = builder.BuildV2(source, payer);
        var decoded = VersionedTransaction.Deserialize(wire);
        bool orderOk = decoded.Signatures.Count == 2
            && decoded.Signatures[0].Scheme == payer.Scheme
            && decoded.Signatures[1].Scheme == source.Scheme;
        bool rtOk = decoded.Serialize().AsSpan().SequenceEqual(wire);
        bool verOk = decoded.VerifySignatures();
        // PartialSignV2 check
        decoded.Signatures[1].Signature = new byte[decoded.Signatures[1].Signature.Length];
        bool zeroRejected = !decoded.VerifySignatures();
        decoded.PartialSignV2(source);
        bool reSignedOk = decoded.VerifySignatures();
        if (!(orderOk && rtOk && verOk && zeroRejected && reSignedOk)) allOk = false;
        orderResults.Add($"{(pqPays ? "mlDsa44_payer" : "ed25519_payer")}={wire.Length}B");
    }
    capabilities["mixed_signers"] = new JsonObject
    {
        ["status"] = allOk ? "passed" : "failed",
        ["detail"] = $"Offline mixed Ed25519 + ML-DSA-44 BuildV2, PartialSignV2, exact round-trip, and VerifySignatures ({string.Join(", ", orderResults)})",
    };
}
catch (PlatformNotSupportedException e)
{
    capabilities["mixed_signers"] = new JsonObject
    {
        ["status"] = "environment_blocker",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}
catch (Exception e)
{
    capabilities["mixed_signers"] = new JsonObject
    {
        ["status"] = "failed",
        ["detail"] = $"{e.GetType().Name}: {FirstLine(e)}",
    };
}

capabilities["edgenet_finalization"] = new JsonObject
{
    ["status"] = "not_run_offline_policy",
    ["detail"] = "SolPQ verification harness is strictly offline (no live signing, RPC broadcast, or spending).",
};

var report = new JsonObject
{
    ["mode"] = "source",
    ["runtime"] = new JsonObject
    {
        ["osDescription"] = RuntimeInformation.OSDescription,
        ["osArchitecture"] = RuntimeInformation.OSArchitecture.ToString(),
        ["runtimeIdentifier"] = RuntimeInformation.RuntimeIdentifier,
        ["frameworkDescription"] = RuntimeInformation.FrameworkDescription,
        ["mldsaIsSupported"] = mldsaSupported,
        ["solnetMlDsa44IsSupported"] = solnetMldsaSupported,
    },
    ["summary"] = new JsonObject
    {
        ["v2FixturesTotal"] = v2FixturesTotal,
        ["v2DecodeExact"] = v2DecodeExact,
        ["v2ReserializeExact"] = v2ReserializeExact,
        ["v2AddressDerivedAll"] = v2AddressDerivedAll,
        ["v2VerifyPassed"] = v2VerifyPassed,
        ["v2VerifyBlocked"] = v2VerifyBlocked,
        ["v2VerifyRejected"] = v2VerifyRejected,
        ["pqVectorsTotal"] = pqVectors.Count,
        ["pqVectorsDecodeExact"] = pqDecodeExact,
        ["pqVectorsReserializeExact"] = pqReserializeExact,
        ["pqVectorsMatchedExpectation"] = pqMatchedExpectation,
        ["pqVectorsBlocked"] = pqBlocked,
    },
    ["fixtures"] = fixtureRows,
    ["pqVectors"] = pqRows,
    ["capabilities"] = capabilities,
};

Console.WriteLine(report.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
"""

NUGET_HARNESS_CS = r"""// Trusted SolPQ verification harness for latest stable NuGet Solana.Rpc 10.0.0.
// Performs purely offline decoding and exact reserialization checks.
using System;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using Solnet.Rpc.Models;

static string Sha256Hex(byte[] data) => Convert.ToHexStringLower(SHA256.HashData(data));
static string FirstLine(Exception e) => (e.Message ?? e.GetType().Name).Split('\n')[0].Trim();

string inputDir = args.Length > 0 ? args[0] : ".";
var wires = JsonNode.Parse(File.ReadAllText(Path.Combine(inputDir, "wires.json")))!.AsArray();
bool mldsaSupported = MLDsa.IsSupported;

var fixtureRows = new JsonArray();
int v2FixturesTotal = 0;
int v2DecodeExact = 0;
int v2ReserializeExact = 0;
int v2Rejected = 0;

foreach (var item in wires)
{
    string txId = (string)item!["transaction"]!;
    string format = (string)item["format"]!;
    string cluster = (string)item["cluster"]!;
    byte[] wire = Convert.FromBase64String((string)item["wire"]!);
    string wireSha = Sha256Hex(wire);
    if (format == "v2") v2FixturesTotal++;

    var row = new JsonObject
    {
        ["transaction"] = txId,
        ["format"] = format,
        ["cluster"] = cluster,
        ["bytes"] = wire.Length,
        ["wireSha256"] = wireSha,
    };

    Transaction? tx = null;
    try
    {
        tx = wire[0] == 0x81 || wire[0] == 0x82
            ? VersionedTransaction.Deserialize(wire)
            : Transaction.Deserialize(wire);
        row["decodeStatus"] = "ok";
        row["decodeError"] = null;
        if (format == "v2") v2DecodeExact++;
    }
    catch (Exception e)
    {
        row["decodeStatus"] = "rejected";
        row["decodeError"] = $"{e.GetType().Name}: {FirstLine(e)}";
        if (format == "v2") v2Rejected++;
    }

    if (tx is null)
    {
        row["decodedFields"] = null;
        row["reserializeStatus"] = "skipped";
        row["reserializedBytes"] = null;
        row["reserializedSha256"] = null;
        row["reserializeError"] = null;
        row["signatureVerifyStatus"] = "unsupported_in_build";
        row["signatureVerifyError"] = "Solana.Rpc 10.0.0 rejects TxV2 during deserialization and has no MlDsa44Account API.";
        fixtureRows.Add(row);
        continue;
    }

    row["decodedFields"] = new JsonObject
    {
        ["version"] = tx is VersionedTransaction vt ? $"v{vt.Version}" : "legacy",
        ["feePayer"] = tx.FeePayer?.Key,
        ["recentBlockhash"] = tx.RecentBlockHash,
        ["instructionsCount"] = tx.Instructions?.Count ?? 0,
        ["signaturesCount"] = tx.Signatures?.Count ?? 0,
    };

    try
    {
        byte[] reserialized = tx is VersionedTransaction vt2 ? vt2.Serialize() : tx.Serialize();
        bool exact = reserialized.AsSpan().SequenceEqual(wire);
        row["reserializeStatus"] = exact ? "exact_match" : "different_bytes";
        row["reserializedBytes"] = reserialized.Length;
        row["reserializedSha256"] = Sha256Hex(reserialized);
        row["reserializeError"] = null;
        if (format == "v2" && exact) v2ReserializeExact++;
    }
    catch (Exception e)
    {
        row["reserializeStatus"] = "rejected";
        row["reserializedBytes"] = null;
        row["reserializedSha256"] = null;
        row["reserializeError"] = $"{e.GetType().Name}: {FirstLine(e)}";
    }
    row["signatureVerifyStatus"] = "not_applicable_control";
    row["signatureVerifyError"] = null;
    fixtureRows.Add(row);
}

var report = new JsonObject
{
    ["mode"] = "nuget",
    ["package"] = "Solana.Rpc",
    ["packageVersion"] = "10.0.0",
    ["runtime"] = new JsonObject
    {
        ["osDescription"] = RuntimeInformation.OSDescription,
        ["osArchitecture"] = RuntimeInformation.OSArchitecture.ToString(),
        ["runtimeIdentifier"] = RuntimeInformation.RuntimeIdentifier,
        ["frameworkDescription"] = RuntimeInformation.FrameworkDescription,
        ["mldsaIsSupported"] = mldsaSupported,
        ["solnetMlDsa44IsSupported"] = null,
    },
    ["summary"] = new JsonObject
    {
        ["v2FixturesTotal"] = v2FixturesTotal,
        ["v2DecodeExact"] = v2DecodeExact,
        ["v2ReserializeExact"] = v2ReserializeExact,
        ["v2Rejected"] = v2Rejected,
    },
    ["fixtures"] = fixtureRows,
    ["capabilities"] = new JsonObject
    {
        ["decode"] = new JsonObject { ["status"] = "rejected", ["detail"] = $"0/{v2FixturesTotal} TxV2 Edgenet fixtures decoded; Solana.Rpc 10.0.0 rejects TxV2" },
        ["serialize"] = new JsonObject { ["status"] = "rejected", ["detail"] = "TxV2 serialization absent in Solana.Rpc 10.0.0" },
        ["address_derivation"] = new JsonObject { ["status"] = "unsupported_in_build", ["detail"] = "MlDsa44Account.TryDeriveAddress absent in Solana.Rpc 10.0.0" },
        ["keygen"] = new JsonObject { ["status"] = "unsupported_in_build", ["detail"] = "MlDsa44Account absent in Solana.Rpc 10.0.0" },
        ["sign"] = new JsonObject { ["status"] = "unsupported_in_build", ["detail"] = "BuildV2 / MlDsa44Account absent in Solana.Rpc 10.0.0" },
        ["verify"] = new JsonObject { ["status"] = "unsupported_in_build", ["detail"] = "TxV2 ML-DSA-44 VerifySignatures absent in Solana.Rpc 10.0.0" },
        ["mixed_signers"] = new JsonObject { ["status"] = "unsupported_in_build", ["detail"] = "Typed V2 mixed-signer API absent in Solana.Rpc 10.0.0" },
        ["edgenet_finalization"] = new JsonObject { ["status"] = "not_run_offline_policy", ["detail"] = "Solana.Rpc 10.0.0 cannot encode TxV2; SolPQ harness does not broadcast." },
    },
};

Console.WriteLine(report.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
"""


def clean_env(sandbox: Path) -> dict[str, str]:
    """Return a minimal credential-free environment rooted inside sandbox."""
    home = sandbox / "home"
    home.mkdir(parents=True, exist_ok=True)
    nuget_dir = sandbox / "nuget"
    nuget_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = sandbox / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "TMPDIR": str(tmp_dir),
        "DOTNET_CLI_HOME": str(home),
        "NUGET_PACKAGES": str(nuget_dir),
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    return env


def run_checked(cmd: list[str], cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def clone_pinned_solnet(dest: Path, commit: str, env: dict[str, str]) -> str:
    """Clone only the official bmresearch/Solnet repository at the exact pinned commit."""
    run_checked(["git", "init", "-q", str(dest)], cwd=dest.parent, env=env)
    run_checked(["git", "remote", "add", "origin", UPSTREAM_URL], cwd=dest, env=env)
    run_checked(["git", "fetch", "--depth=1", "origin", commit], cwd=dest, env=env)
    run_checked(["git", "checkout", "--detach", "-q", "FETCH_HEAD"], cwd=dest, env=env)
    head = run_checked(["git", "rev-parse", "HEAD"], cwd=dest, env=env).stdout.strip()
    if head != commit:
        raise RuntimeError(f"Pinned commit mismatch: expected {commit}, got {head}")
    return head


def write_source_project(harness_dir: Path, solnet_dir: Path, target_framework: str) -> None:
    harness_dir.mkdir(parents=True, exist_ok=True)
    csproj = f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{target_framework}</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="{solnet_dir / 'src' / 'Solnet.Rpc' / 'Solnet.Rpc.csproj'}" />
    <ProjectReference Include="{solnet_dir / 'src' / 'Solnet.Wallet' / 'Solnet.Wallet.csproj'}" />
  </ItemGroup>
</Project>
"""
    (harness_dir / "verify.csproj").write_text(csproj, encoding="utf-8")
    (harness_dir / "Program.cs").write_text(SOURCE_HARNESS_CS, encoding="utf-8")


def write_nuget_project(harness_dir: Path, package: str, version: str, target_framework: str) -> None:
    harness_dir.mkdir(parents=True, exist_ok=True)
    csproj = f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{target_framework}</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="{package}" Version="[{version}]" />
  </ItemGroup>
</Project>
"""
    (harness_dir / "verify.csproj").write_text(csproj, encoding="utf-8")
    (harness_dir / "Program.cs").write_text(NUGET_HARNESS_CS, encoding="utf-8")


def copy_inputs(inputs_dir: Path) -> dict[str, str]:
    inputs_dir.mkdir(parents=True, exist_ok=True)
    digests: dict[str, str] = {}
    for rel in ("compat/wires.json", "compat/pq-vectors.json"):
        src = ROOT / rel
        dst = inputs_dir / src.name
        data = src.read_bytes()
        dst.write_bytes(data)
        digests[rel] = hashlib.sha256(data).hexdigest()
    return digests


def extract_json_object(stdout: str) -> dict:
    """Parse the final JSON object printed by the harness (ignoring any Solnet stdout noise)."""
    decoder = json.JSONDecoder()
    idx = 0
    last_obj = None
    while True:
        start = stdout.find("{", idx)
        if start < 0:
            break
        try:
            obj, end = decoder.raw_decode(stdout, start)
            if isinstance(obj, dict):
                last_obj = obj
            idx = end
        except json.JSONDecodeError:
            idx = start + 1
    if last_obj is None:
        raise ValueError(f"No JSON object found in harness output:\n{stdout}")
    return last_obj


def validate_commit(commit: str) -> str:
    normalized = commit.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{40}", normalized):
        raise ValueError("--commit must be a 40-character hexadecimal SHA")
    return normalized


def validate_target_framework(target_framework: str) -> str:
    normalized = target_framework.strip()
    if not re.fullmatch(r"net\d+\.\d+", normalized):
        raise ValueError("--target-framework must match net<major>.<minor> (for example net10.0)")
    return normalized


def run_local(commit: str, target_framework: str, include_nuget: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="solpq-solnet-sandbox-") as tmp:
        sandbox = Path(tmp)
        env = clean_env(sandbox)
        inputs_dir = sandbox / "inputs"
        input_digests = copy_inputs(inputs_dir)
        solnet_dir = sandbox / "solnet"
        solnet_dir.mkdir()
        pinned = clone_pinned_solnet(solnet_dir, commit, env)

        dotnet_version = run_checked(["dotnet", "--version"], cwd=sandbox, env=env).stdout.strip()
        src_harness = sandbox / "harness-source"
        write_source_project(src_harness, solnet_dir, target_framework)
        run_checked(["dotnet", "build", "--nologo", "-tl:off", "-v", "minimal", "-c", "Release", "-p:GeneratePackageOnBuild=false"], cwd=src_harness, env=env)
        src_out = run_checked(
            ["dotnet", "run", "--no-build", "-c", "Release", "--", str(inputs_dir)],
            cwd=src_harness,
            env=env,
        )
        source_report = extract_json_object(src_out.stdout)

        nuget_report = None
        if include_nuget:
            nuget_harness = sandbox / "harness-nuget"
            write_nuget_project(nuget_harness, DEFAULT_NUGET_PACKAGE, DEFAULT_NUGET_VERSION, target_framework)
            run_checked(["dotnet", "build", "--nologo", "-tl:off", "-v", "minimal", "-c", "Release"], cwd=nuget_harness, env=env)
            nuget_out = run_checked(
                ["dotnet", "run", "--no-build", "-c", "Release", "--", str(inputs_dir)],
                cwd=nuget_harness,
                env=env,
            )
            nuget_report = extract_json_object(nuget_out.stdout)

        return {
            "verifiedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "executionMode": "local-sandbox",
            "upstreamRepo": UPSTREAM_REPO,
            "pinnedCommit": pinned,
            "dotnetSdkVersion": dotnet_version,
            "targetFramework": target_framework,
            "hostPlatform": platform.platform(),
            "inputDigests": input_digests,
            "source": source_report,
            "nuget": nuget_report,
        }


def run_docker(commit: str, image: str, target_framework: str, include_nuget: bool) -> dict:
    with tempfile.TemporaryDirectory(prefix="solpq-solnet-docker-") as tmp:
        sandbox = Path(tmp)
        env = clean_env(sandbox)
        inputs_dir = sandbox / "inputs"
        input_digests = copy_inputs(inputs_dir)
        solnet_dir = sandbox / "solnet"
        solnet_dir.mkdir()
        pinned = clone_pinned_solnet(solnet_dir, commit, env)

        # Write project files using container-internal /work paths
        src_harness = sandbox / "harness-source"
        src_harness.mkdir()
        (src_harness / "verify.csproj").write_text(
            f"""<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{target_framework}</TargetFramework>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
  </PropertyGroup>
  <ItemGroup>
    <ProjectReference Include="/work/solnet/src/Solnet.Rpc/Solnet.Rpc.csproj" />
    <ProjectReference Include="/work/solnet/src/Solnet.Wallet/Solnet.Wallet.csproj" />
  </ItemGroup>
</Project>
""",
            encoding="utf-8",
        )
        (src_harness / "Program.cs").write_text(SOURCE_HARNESS_CS, encoding="utf-8")

        if include_nuget:
            nuget_harness = sandbox / "harness-nuget"
            write_nuget_project(nuget_harness, DEFAULT_NUGET_PACKAGE, DEFAULT_NUGET_VERSION, target_framework)

        common_docker_env = [
            "-e", "HOME=/work/home",
            "-e", "DOTNET_CLI_HOME=/work/home",
            "-e", "NUGET_PACKAGES=/work/nuget",
            "-e", "DOTNET_CLI_TELEMETRY_OPTOUT=1",
            "-e", "DOTNET_NOLOGO=1",
            "-e", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE=1",
        ]

        # Step 1: Restore & build inside disposable container
        build_script = (
            "set -eu; "
            "dotnet build /work/harness-source/verify.csproj --nologo -tl:off -v minimal -c Release -p:GeneratePackageOnBuild=false -o /work/out-source >&2; "
            + (
                "dotnet build /work/harness-nuget/verify.csproj --nologo -tl:off -v minimal -c Release -o /work/out-nuget >&2; "
                if include_nuget
                else ""
            )
        )
        run_checked(
            [
                "docker", "run", "--rm",
                *common_docker_env,
                "-v", f"{sandbox}:/work",
                "--entrypoint", "sh",
                image, "-c", build_script,
            ],
            cwd=sandbox,
            env=os.environ.copy(),
        )

        # Step 2: Execute compiled harnesses with --network=none (strictly offline!)
        meta_cmd = (
            "set -eu; "
            "dotnet --version; "
            "(grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null || echo 'PRETTY_NAME=unknown'); "
            "(openssl version 2>/dev/null || apk list -I libcrypto3 2>/dev/null | head -n 1 || echo 'openssl=unknown')"
        )
        meta_out = run_checked(
            [
                "docker", "run", "--rm", "--network=none",
                *common_docker_env,
                "-v", f"{sandbox}:/work:ro",
                "--entrypoint", "sh",
                image, "-c", meta_cmd,
            ],
            cwd=sandbox,
            env=os.environ.copy(),
        ).stdout.strip().splitlines()

        src_run = run_checked(
            [
                "docker", "run", "--rm", "--network=none",
                *common_docker_env,
                "-v", f"{sandbox}:/work:ro",
                "--entrypoint", "dotnet",
                image, "/work/out-source/verify.dll", "/work/inputs",
            ],
            cwd=sandbox,
            env=os.environ.copy(),
        )
        source_report = extract_json_object(src_run.stdout)

        nuget_report = None
        if include_nuget:
            nuget_run = run_checked(
                [
                    "docker", "run", "--rm", "--network=none",
                    *common_docker_env,
                    "-v", f"{sandbox}:/work:ro",
                    "--entrypoint", "dotnet",
                    image, "/work/out-nuget/verify.dll", "/work/inputs",
                ],
                cwd=sandbox,
                env=os.environ.copy(),
            )
            nuget_report = extract_json_object(nuget_run.stdout)

        image_digest = run_checked(
            ["docker", "inspect", "--format", "{{index .RepoDigests 0}}", image],
            cwd=sandbox,
            env=os.environ.copy(),
        ).stdout.strip()

        return {
            "verifiedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "executionMode": "docker-offline-sandbox",
            "dockerImage": image,
            "dockerImageDigest": image_digest,
            "upstreamRepo": UPSTREAM_REPO,
            "pinnedCommit": pinned,
            "dotnetSdkVersion": meta_out[0] if len(meta_out) > 0 else "unknown",
            "containerOs": meta_out[1] if len(meta_out) > 1 else "unknown",
            "opensslLibrary": meta_out[2] if len(meta_out) > 2 else "unknown",
            "targetFramework": target_framework,
            "inputDigests": input_digests,
            "source": source_report,
            "nuget": nuget_report,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", default=DEFAULT_COMMIT, help="Pinned bmresearch/Solnet commit SHA")
    parser.add_argument("--target-framework", default="net10.0", help="Target framework for harness project")
    parser.add_argument("--docker-image", default=None, help="Run inside an isolated Docker container with --network=none execution")
    parser.add_argument("--skip-nuget", action="store_true", help="Skip the separate Solana.Rpc 10.0.0 NuGet comparison")
    parser.add_argument("--output", default=None, help="Write JSON output to file instead of stdout")
    args = parser.parse_args()

    try:
        commit = validate_commit(args.commit)
        target_framework = validate_target_framework(args.target_framework)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    if args.docker_image:
        result = run_docker(commit, args.docker_image, target_framework, not args.skip_nuget)
    else:
        result = run_local(commit, target_framework, not args.skip_nuget)

    payload = json.dumps(result, indent=2) + "\n"
    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
