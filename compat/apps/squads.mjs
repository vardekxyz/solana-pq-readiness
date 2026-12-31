// Replay the pinned Squads transaction-reader prefix without executing upstream code.
// The RPC ceiling is modeled separately from direct injection of saved bytes.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { parseArgs } from "node:util";
import { pathToFileURL } from "node:url";
import { readPinnedSource } from "./pinned-source.mjs";

export const repo = "Squads-Protocol/smart-account-program";
export const commit = "339f2e281b068afd6d93cb68930f746f8b0aa192";
export const path = "sdk/smart-account-core/src/fetch.ts";
export const sha256 =
  "866e64b009e8178f72fe560d32b8f6a283f29a9093029a6295632b0e2b13ac41";
export const request = {
  encoding: "base64",
  maxSupportedTransactionVersion: 1,
  commitment: "confirmed",
};
const requiredSource = [
  `getTransaction(signature, { encoding: '${request.encoding}', maxSupportedTransactionVersion: ${request.maxSupportedTransactionVersion}, commitment: '${request.commitment}' })`,
  "const keys = [...message.staticAccounts,",
  "getTransactionDecoder().decode(fromBase64(tx.transaction[0]))",
  "getCompiledTransactionMessageDecoder().decode(messageBytes)",
];

export function verifySource(source) {
  for (const fragment of requiredSource)
    assert.equal(
      source.split(fragment).length,
      2,
      `Pinned source must contain exactly one ${fragment}`,
    );
}

export function replay(wires, decoder, messageDecoder) {
  return wires.map(({ transaction, format, wire, bytes }) => {
    const input = Buffer.from(wire, "base64");
    assert.equal(input.length, bytes);
    const version = { legacy: "legacy", v0: 0, v1: 1, v2: 2 }[format];
    assert.notEqual(version, undefined);
    const row = {
      transaction,
      format,
      bytes,
      wireSha256: createHash("sha256").update(input).digest("hex"),
      withinRequestedVersion:
        version === "legacy" ||
        version <= request.maxSupportedTransactionVersion,
    };
    let tx;
    try {
      tx = decoder.decode(input);
    } catch {
      return { ...row, result: "failed", stage: "transaction_decoder" };
    }
    let message;
    try {
      message = messageDecoder.decode(tx.messageBytes);
    } catch {
      return { ...row, result: "failed", stage: "message_decoder" };
    }
    if (message.version !== version)
      return { ...row, result: "failed", stage: "message_version" };
    if (!Array.isArray(message.staticAccounts))
      return { ...row, result: "failed", stage: "static_accounts" };
    return {
      ...row,
      result: "decoded",
      decodedVersion: message.version,
      staticAccounts: message.staticAccounts.length,
    };
  });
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
  return {
    id,
    version: pkg.version,
    outcomes: replay(
      wires,
      kit.getTransactionDecoder(),
      kit.getCompiledTransactionMessageDecoder(),
    ),
  };
}

async function main() {
  const { values } = parseArgs({
    options: {
      source: { type: "string" },
      json: { type: "boolean" },
      compare: { type: "boolean" },
    },
  });
  const source = await readPinnedSource({
    url: `https://raw.githubusercontent.com/${repo}/${commit}/${path}`,
    sha256,
    sourceFile: values.source,
  });
  verifySource(source.toString());
  const wires = (await import("../wires.json", { with: { type: "json" } }))
    .default;
  const variants = [
    variant("locked", "./package.json", "@solana/kit", "8.6.0", wires),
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
    path,
    sha256,
    method: "resolveCreatedAccount.transactionLookupDecodePrefix",
    request,
    scope:
      "Request version eligibility and injected bytes through static account decoding only. No live RPC, account resolution or application verdict.",
    variants,
  };
  if (values.json) console.log(JSON.stringify(report, null, 2));
  else {
    console.log(
      "Pinned RPC maximum version",
      request.maxSupportedTransactionVersion,
    );
    for (const v of variants)
      console.log(
        v.id,
        v.version,
        v.outcomes.map((o) => o.format + ":" + (o.stage ?? o.result)).join(" "),
      );
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  await main();
