// Compare the pinned calculator's arithmetic with Solana's documented formula.
// The optional RPC check builds unsigned messages only. It never signs or sends one.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { basename } from "node:path";
import { parseArgs } from "node:util";
import BigNumber from "bignumber.js";
import { readPinnedSource } from "./pinned-source.mjs";

export const repo = "MetaMask/internal-snaps";
export const commit = "3758802056f526a5eed1ab40ac40a485fc5ff1e2";
export const path =
  "packages/solana-wallet-snap/src/core/fees/FeeCalculator.ts";
export const sha256 =
  "413cad6d757714c73a5f5c2ba8b4a2f52b791924f7c0f7de5da5229119066922";
export const endpoint = "https://api.mainnet-beta.solana.com";
export const cases = [
  [200000, 0],
  [200000, 1],
  [200000, 5],
  [200001, 5],
];

const required = [
  "value.dividedToIntegerBy(",
  "MICRO_LAMPORTS_PER_LAMPORTS.toString())",
];
const microLamportsPerLamport = 1_000_000n;

export function verifySource(source) {
  for (const fragment of required)
    assert.equal(
      source.split(fragment).length,
      2,
      `Pinned fee calculator must contain exactly one ${fragment}`,
    );
}

export function priorityFees(units, microLamports) {
  const product = BigInt(units) * BigInt(microLamports);
  const pinned = BigInt(
    new BigNumber(units)
      .multipliedBy(String(microLamports))
      .dividedToIntegerBy(microLamportsPerLamport.toString())
      .toString(),
  );
  const documented =
    (product + microLamportsPerLamport - 1n) / microLamportsPerLamport;
  return {
    units,
    microLamports,
    pinnedPriorityLamports: Number(pinned),
    documentedPriorityLamports: Number(documented),
    differs: pinned !== documented,
  };
}

export function projection() {
  return {
    schemaVersion: 1,
    repo,
    commit,
    path,
    sha256,
    method: "pinnedFloorComparedWithDocumentedCeil",
    scope:
      "Pinned arithmetic comparison and optional unsigned getFeeForMessage reads. No wallet connection, signing, submission, confirmation, or balance access.",
    cases: cases.map(([units, microLamports]) =>
      priorityFees(units, microLamports),
    ),
  };
}

async function rpc(method, params, fetchImpl, requestId) {
  const response = await fetchImpl(endpoint, {
    method: "POST",
    redirect: "error",
    signal: AbortSignal.timeout(10000),
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      jsonrpc: "2.0",
      id: requestId.value++,
      method,
      params,
    }),
  });
  assert(response.ok, `${method} HTTP ${response.status}`);
  const body = await response.json();
  assert.equal(body.id, requestId.value - 1, `${method} response ID`);
  assert.equal(body.error, undefined, `${method} RPC error`);
  return body.result;
}

export async function liveProjection(fetchImpl = fetch) {
  const web3 = createRequire(import.meta.url)("@solana/web3.js");
  const requestId = { value: 1 };
  const { value: latest } = await rpc(
    "getLatestBlockhash",
    [{ commitment: "finalized" }],
    fetchImpl,
    requestId,
  );
  assert.equal(typeof latest.blockhash, "string", "blockhash");
  const payerKey = new web3.PublicKey(Buffer.alloc(32, 7));
  const formats = [];
  for (const format of ["legacy", "v0"]) {
    const observations = [];
    for (const [units, microLamports] of cases) {
      const message = new web3.TransactionMessage({
        payerKey,
        recentBlockhash: latest.blockhash,
        instructions: [
          web3.ComputeBudgetProgram.setComputeUnitLimit({ units }),
          web3.ComputeBudgetProgram.setComputeUnitPrice({ microLamports }),
        ],
      });
      const compiled =
        format === "legacy"
          ? message.compileToLegacyMessage()
          : message.compileToV0Message();
      const encoded = Buffer.from(compiled.serialize()).toString("base64");
      const result = await rpc(
        "getFeeForMessage",
        [encoded, { commitment: "finalized" }],
        fetchImpl,
        requestId,
      );
      assert(
        Number.isSafeInteger(result.value) && result.value >= 0,
        "fee value",
      );
      assert(
        Number.isSafeInteger(result.context.slot) && result.context.slot > 0,
        "fee context",
      );
      observations.push({
        units,
        microLamports,
        slot: result.context.slot,
        feeLamports: result.value,
      });
    }
    formats.push({ format, observations });
  }
  return { endpoint, checkedAt: new Date().toISOString(), formats };
}

async function main() {
  const { values } = parseArgs({
    options: {
      "source-dir": { type: "string" },
      check: { type: "boolean" },
      live: { type: "boolean" },
      json: { type: "boolean" },
    },
  });
  const source = await readPinnedSource({
    url: `https://raw.githubusercontent.com/${repo}/${commit}/${path}`,
    sha256,
    sourceFile:
      values["source-dir"] && `${values["source-dir"]}/${basename(path)}`,
  });
  verifySource(source.toString());
  const report = projection();
  if (values.check) {
    const file = new URL("../../data/fee-rounding.json", import.meta.url);
    const { live, ...saved } = JSON.parse(readFileSync(file, "utf8"));
    assert.deepEqual(report, saved);
  }
  if (values.live) report.live = await liveProjection();
  if (values.json || values.live) console.log(JSON.stringify(report, null, 2));
  else
    console.log(
      report.cases
        .map(
          (row) =>
            `${row.units}/${row.microLamports}:${row.pinnedPriorityLamports}/${row.documentedPriorityLamports}`,
        )
        .join(" "),
    );
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
