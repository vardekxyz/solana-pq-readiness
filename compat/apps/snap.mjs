// Replay the pinned MetaMask fee-normalization prefix without executing upstream code.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { basename, join } from "node:path";
import { parseArgs } from "node:util";
import { pathToFileURL } from "node:url";
import { readPinnedSource } from "./pinned-source.mjs";

export const repo = "MetaMask/internal-snaps";
export const commit = "3758802056f526a5eed1ab40ac40a485fc5ff1e2";
export const paths = {
  base64:
    "packages/solana-wallet-snap/src/core/fees/normalizers/normalizeBase64EncodedTransaction.ts",
  transaction:
    "packages/solana-wallet-snap/src/core/fees/normalizers/normalizeKitTransaction.ts",
  message:
    "packages/solana-wallet-snap/src/core/fees/normalizers/normalizeCompiledTransactionMessage.ts",
};
export const hashes = {
  base64: "2a7381097230cd71e3f85ef6361f117a1197ecf13c42125f842fc253b630ba7b",
  transaction:
    "35e20f9b81cf00b4285752bfc9c36b30f512153b26e221a4455c6d79da9a4243",
  message: "e2b1eac383f933f4d3dbcf59151bb35e209064193a0e4aa42a5536ba73cc0e9e",
};
const required = {
  base64: ["getBase64Encoder().encode", "getTransactionDecoder().decode"],
  transaction: [
    "getCompiledTransactionMessageDecoder().decode",
    "    normalizeCompiledTransactionMessage,",
  ],
  message: [
    "compiledTransactionMessage.version === 'legacy'",
    "compiledTransactionMessage.version === 0",
    "Version 1 transaction messages are not supported",
    "compiledTransactionMessage.staticAccounts[item.programAddressIndex]",
  ],
};

export function verifySource(name, source) {
  for (const fragment of required[name])
    assert.equal(
      source.split(fragment).length,
      2,
      `Pinned ${name} source must contain exactly one ${fragment}`,
    );
}

export function replay(wires, kit) {
  return wires.map(({ transaction, format, wire, bytes }) => {
    const raw = Buffer.from(wire, "base64");
    assert.equal(raw.length, bytes);
    const row = {
      transaction,
      format,
      bytes,
      wireSha256: createHash("sha256").update(raw).digest("hex"),
    };
    const input = kit.getBase64Encoder().encode(wire);
    assert.deepEqual(Buffer.from(input), raw);
    let decoded;
    try {
      decoded = kit.getTransactionDecoder().decode(input);
    } catch {
      return { ...row, result: "failed", stage: "transaction_decoder" };
    }
    let message;
    try {
      message = kit
        .getCompiledTransactionMessageDecoder()
        .decode(decoded.messageBytes);
    } catch {
      return { ...row, result: "failed", stage: "message_decoder" };
    }
    const expected = { legacy: "legacy", v0: 0, v1: 1, v2: 2 }[format];
    assert.notEqual(expected, undefined);
    if (message.version !== expected)
      return { ...row, result: "failed", stage: "message_version" };
    if (message.version !== "legacy" && message.version !== 0)
      return {
        ...row,
        result: "rejected",
        stage: "wallet_version_gate",
        decodedVersion: message.version,
      };
    for (const instruction of message.instructions) {
      if (message.staticAccounts[instruction.programAddressIndex] === undefined)
        return { ...row, result: "failed", stage: "program_address_index" };
    }
    return {
      ...row,
      result: "passed_prefix",
      decodedVersion: message.version,
      staticAccounts: message.staticAccounts.length,
    };
  });
}

function variant(id, base, name, expected, wires) {
  const load = createRequire(new URL(base, import.meta.url));
  const kit = load(name);
  const pkg = JSON.parse(
    readFileSync(new URL("../package.json", pathToFileURL(load.resolve(name)))),
  );
  assert.equal(pkg.name, "@solana/kit");
  assert.equal(pkg.version, expected);
  return { id, version: pkg.version, outcomes: replay(wires, kit) };
}

async function sourceFiles(sourceDir) {
  await Promise.all(
    Object.entries(paths).map(async ([name, path]) => {
      const source = await readPinnedSource({
        url: `https://raw.githubusercontent.com/${repo}/${commit}/${path}`,
        sha256: hashes[name],
        sourceFile: sourceDir && join(sourceDir, basename(path)),
      });
      const text = source.toString();
      verifySource(name, text);
    }),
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
    variant("locked", "../libraries/package.json", "kit-8.3.0", "8.3.0", wires),
  ];
  if (values.compare)
    variants.push(
      variant(
        "experimental",
        "../js/package.json",
        "kit-experimental",
        "8.7.0-experimental-20261222145545",
        wires,
      ),
    );
  const report = {
    schemaVersion: 1,
    repo,
    commit,
    paths,
    hashes,
    sdk: "@solana/kit",
    method: "feeNormalization.transactionAndMessagePrefix",
    scope:
      "Transaction decoding, the exact legacy/V0 wallet version gate, and program-address indexing only. No signing, fee calculation, RPC, confirmation, UI, or wallet verdict.",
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
