// Replay the pinned LI.FI wallet-adapter prefix without executing upstream code.
// It records local codec behavior only. It never signs, broadcasts, or calls an RPC.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { basename, join } from "node:path";
import { createRequire } from "node:module";
import { parseArgs } from "node:util";
import { pathToFileURL } from "node:url";
import { readPinnedSource } from "./pinned-source.mjs";

export const repo = "lifinance/sdk";
export const commit = "5c3823be2ad349f27dc52d501e05dab63f835a2f";
export const paths = {
  adapter: "packages/sdk-provider-solana/src/utils/KeypairWalletAdapter.ts",
  stored: "packages/sdk-provider-solana/src/utils/storedTransactions.ts",
  lifetime: "packages/sdk-provider-solana/src/utils/getTransactionLifetime.ts",
  send: "packages/sdk-provider-solana/src/actions/sendAndConfirmTransaction.ts",
  confirm: "packages/sdk-provider-solana/src/confirmation/confirmSignature.ts",
};
export const hashes = {
  adapter: "30dfb6b40dd6197517b9d03cec17a14763a571e360ec013cf412363a135497a9",
  stored: "b88a761229e1b1277fe4682a876db6f351dc612db03218d6a10f15e691388260",
  lifetime: "c147cb757b3db7661ea00685205ca179c3f3a35e289bee374328e76b554c1165",
  send: "38db719016ca1856843f51e50669c84889b4551d0b986d7fffb6e6243e299881",
  confirm: "f66e6e73d54551b9d0a38bef88ceea0683d909519fe5cfea7c3971f25f1ee3eb",
};

const required = {
  adapter: [
    "supportedTransactionVersions: ['legacy', 0] as const",
    "getTransactionCodec().decode(input.transaction)",
    "assertIsTransactionWithinSizeLimit(transaction)",
    "getBase64EncodedWireTransaction({",
  ],
  stored: ["getTransactionCodec()", "getSignatureFromTransaction(transaction)"],
  lifetime: [
    "getCompiledTransactionMessageDecoder()",
    "getTransactionLifetimeConstraintFromCompiledTransactionMessage(",
    "return { kind: 'unknown' }",
  ],
  send: [
    "getBase64EncodedWireTransaction(signedTransaction)",
    "getSignatureFromTransaction(signedTransaction)",
    "encoding: 'base64' as const",
  ],
  confirm: ["getSignatureStatuses([signature])"],
};

export function verifySource(name, source) {
  for (const fragment of required[name])
    assert.equal(
      source.split(fragment).length,
      2,
      `Pinned ${name} source must contain exactly one ${fragment}`,
    );
}

const versions = { legacy: "legacy", v0: 0, v1: 1, v2: 2 };
function signatureShape(value) {
  const text = String(value);
  return {
    length: text.length,
    hexadecimal64: /^[0-9a-f]{64}$/i.test(text),
  };
}

async function lifetimeKind(kit, transaction) {
  try {
    const message = kit
      .getCompiledTransactionMessageDecoder()
      .decode(transaction.messageBytes);
    const constraint =
      await kit.getTransactionLifetimeConstraintFromCompiledTransactionMessage(
        message,
      );
    return "blockhash" in constraint ? "blockhash" : "nonce";
  } catch {
    return "unknown";
  }
}

export async function replay(wires, kit) {
  const codec = kit.getTransactionCodec();
  return Promise.all(
    wires.map(async ({ transaction, format, wire, bytes, walletTxidHex }) => {
      const input = Buffer.from(wire, "base64");
      assert.equal(input.length, bytes);
      const expected = versions[format];
      assert.notEqual(expected, undefined);
      const row = {
        transaction,
        format,
        bytes,
        wireSha256: createHash("sha256").update(input).digest("hex"),
        advertisedByAdapter: expected === "legacy" || expected === 0,
      };
      let decoded;
      try {
        decoded = codec.decode(input);
      } catch {
        return { ...row, result: "failed", stage: "transaction_decoder" };
      }
      try {
        kit.assertIsTransactionWithinSizeLimit(decoded);
      } catch {
        return { ...row, result: "failed", stage: "size_limit" };
      }
      let message;
      try {
        message = kit
          .getCompiledTransactionMessageDecoder()
          .decode(decoded.messageBytes);
      } catch {
        return { ...row, result: "failed", stage: "message_decoder" };
      }
      if (message.version !== expected)
        return { ...row, result: "failed", stage: "message_version" };
      let serialized;
      let signature;
      try {
        serialized = kit.getBase64EncodedWireTransaction(decoded);
      } catch {
        return { ...row, result: "failed", stage: "serialization" };
      }
      try {
        signature = kit.getSignatureFromTransaction(decoded);
      } catch {
        return { ...row, result: "failed", stage: "lookup_key" };
      }
      if (walletTxidHex !== undefined)
        assert.equal(
          signature,
          walletTxidHex,
          "Kit lookup ID matches wallet transaction ID",
        );
      return {
        ...row,
        result: "decoded",
        decodedVersion: message.version,
        staticAccounts: message.staticAccounts.length,
        wireRoundTrip: serialized === wire,
        lookupKey: signatureShape(signature),
        lifetime: await lifetimeKind(kit, decoded),
      };
    }),
  );
}

function variant(id, base, name, expected, wires) {
  const local = createRequire(new URL(base, import.meta.url));
  const kit = local(name);
  const pkg = JSON.parse(
    readFileSync(
      new URL("../package.json", pathToFileURL(local.resolve(name))),
    ),
  );
  assert.equal(pkg.name, "@solana/kit");
  assert.equal(pkg.version, expected);
  return replay(wires, kit).then((outcomes) => ({
    id,
    version: pkg.version,
    outcomes,
  }));
}

export async function sourceFiles(sourceDir) {
  await Promise.all(
    Object.entries(paths).map(async ([name, path]) => {
      const source = await readPinnedSource({
        url: `https://raw.githubusercontent.com/${repo}/${commit}/${path}`,
        sha256: hashes[name],
        sourceFile: sourceDir && join(sourceDir, basename(path)),
      });
      verifySource(name, source.toString());
    }),
  );
}

export function experimentalReader(wires) {
  return variant(
    "experimental",
    "../js/package.json",
    "kit-experimental",
    "8.7.0-experimental-20261222145545",
    wires,
  );
}

async function main() {
  const { values } = parseArgs({
    options: {
      "source-dir": { type: "string" },
      compare: { type: "boolean" },
      json: { type: "boolean" },
    },
  });
  await sourceFiles(values["source-dir"]);
  const wires = (await import("../wires.json", { with: { type: "json" } }))
    .default;
  const variants = [
    await variant("locked", "./package.json", "@solana/kit", "8.6.0", wires),
  ];
  if (values.compare) variants.push(await experimentalReader(wires));
  const report = {
    schemaVersion: 1,
    repo,
    commit,
    paths,
    hashes,
    sdk: "@solana/kit",
    method: "keypairWalletAdapter.codecSizeSerializationAndLifetimePrefix",
    scope:
      "Codec, size check, wire round trip, transaction lookup-key shape and lifetime recovery only. No signing, wallet connection, RPC, broadcast or confirmation verdict.",
    walletStandard: { supportedTransactionVersions: ["legacy", 0] },
    variants,
  };
  if (values.json) console.log(JSON.stringify(report, null, 2));
  else
    for (const item of variants)
      console.log(
        item.id,
        item.version,
        item.outcomes
          .map((row) => `${row.format}:${row.stage ?? row.result}`)
          .join(" "),
      );
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await main();
