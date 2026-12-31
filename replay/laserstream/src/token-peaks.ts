/**
 * Replay the ten slots with the most Token-2022-attributed modeled 12 KiB
 * overflows in the fixed LaserStream sample. The report is aggregate-only.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { setTimeout as sleep } from "node:timers/promises";
import { parseArgs } from "node:util";
import { b58decode } from "./base58.ts";
import { CAP_12K, ML_DSA_44_SLOT, measureTx, PROGRAMS } from "./model.ts";
import { transactionInput, type RpcTransaction } from "./rpc.ts";
import { decodeWireTransaction, eq } from "./wire.ts";

import { modeledSize, pqSigners } from "./scenarios.ts";

const PEAK_SLOTS = [
  {
    slot: 486386881,
    measured: 234,
    oversized: 216,
    blockhash: "b1jW5FzpfrjBQLpUysjp4SHBKLdm57onJaegbwQYMZy",
  },
  {
    slot: 486378397,
    measured: 224,
    oversized: 194,
    blockhash: "BmZk8S3RWo42BozzixCnhGu2fad9TQtka7nmWrKEsCoM",
  },
  {
    slot: 486354890,
    measured: 197,
    oversized: 185,
    blockhash: "HRn3CD6c5drooCQFdu7MpLsn97Xb2goBKnK244Gh7wTd",
  },
  {
    slot: 486373545,
    measured: 231,
    oversized: 176,
    blockhash: "CcW2RHB9u32poJqfNV2PY2oGTGvzfBsAQFb2xrsrZ8dB",
  },
  {
    slot: 486333526,
    measured: 194,
    oversized: 171,
    blockhash: "4RGHbh1xJJAtTn6uYpxYZPi567yXqiGEACvwwXwCqyek",
  },
  {
    slot: 486364932,
    measured: 202,
    oversized: 171,
    blockhash: "8EejTbN9APFWU9kwQLjYQZvpGYoS2saKmsqNEyxyKw1s",
  },
  {
    slot: 486379261,
    measured: 177,
    oversized: 170,
    blockhash: "46NZx67HVTnHJ5ydu2SqjjEJHW1PSa2498q7i84sWAwP",
  },
  {
    slot: 486337171,
    measured: 180,
    oversized: 162,
    blockhash: "EZCoj4UPXUYfLDpoYiAH48xSmmZBRi9ryoG1U4dWSmX7",
  },
  {
    slot: 486420712,
    measured: 217,
    oversized: 161,
    blockhash: "CXscFpqNXmVjr98HndTbkVAjpkUR1MFQchC8rwtsEG74",
  },
  {
    slot: 486355401,
    measured: 168,
    oversized: 157,
    blockhash: "Z8maTcQxWd7LjWEzWNqSaKukZo6LJ9LYHTXFiYH7J9H",
  },
] as const;
const TOKEN = b58decode(PROGRAMS["Token-2022"][0]!);

type Block = { blockhash: string; transactions: RpcTransaction[] };
type Observation = {
  slot: number;
  count: number;
  signers: number;
  messageBytes: number;
  oneOff: number;
  unfunded: number;
  tag: number;
  succeeded: boolean;
};

export function firstTokenTag(tx: ReturnType<typeof transactionInput>) {
  const decoded = decodeWireTransaction(tx.raw, tx.rpcVersion);

  const keys = [
    ...decoded.staticKeys,
    ...tx.meta.loadedWritable,
    ...tx.meta.loadedReadonly,
  ];
  return decoded.instructions.flatMap((ix) =>
    eq(keys[ix.programIdIndex]!, TOKEN) ? [ix.data[0] ?? -1] : [],
  )[0];
}

export function summarizePeak(
  rows: Observation[],
  pins: { slot: number; blockhash: string }[],
) {
  const signerCounts = new Map<number, number>();
  const tagCounts = new Map<number, number>();
  let successful = 0;
  let newlyFundedFit = 0;
  let zeroPreBalanceFit = 0;
  const capacity = new Map<string, number>();
  const successfulBySigner = new Map<number, number>();
  for (const row of rows) {
    assert(
      Number.isSafeInteger(row.slot) &&
        Number.isSafeInteger(row.count) &&
        row.count > 0,
      "invalid peak slot",
    );
    assert(
      Number.isSafeInteger(row.signers) && row.signers > 0,
      "invalid signer count",
    );
    assert(
      Number.isInteger(row.tag) && row.tag >= -1 && row.tag <= 255,
      "invalid Token-2022 tag",
    );
    const { messageBytes, signers, oneOff, unfunded, count } = row;
    assert(
      [messageBytes, oneOff, unfunded].every(
        (n) => Number.isSafeInteger(n) && n >= 0,
      ) && oneOff + unfunded < signers,
      "invalid signer inputs",
    );
    const fits = (pq: number) =>
      modeledSize(messageBytes, pq, signers) <= CAP_12K;
    assert(!fits(signers) && fits(0), "expected a modeled PQ overflow");
    let maxPQ = signers - 1;
    while (!fits(maxPQ)) maxPQ--;
    const key = JSON.stringify([signers, maxPQ]);
    capacity.set(key, (capacity.get(key) ?? 0) + count);
    if (fits(pqSigners("wallets", signers, oneOff, unfunded)))
      newlyFundedFit += count;
    if (fits(pqSigners("funded", signers, oneOff, unfunded)))
      zeroPreBalanceFit += count;
    signerCounts.set(
      row.signers,
      (signerCounts.get(row.signers) ?? 0) + row.count,
    );
    tagCounts.set(row.tag, (tagCounts.get(row.tag) ?? 0) + row.count);
    if (row.succeeded)
      successfulBySigner.set(
        row.signers,
        (successfulBySigner.get(row.signers) ?? 0) + row.count,
      );
    successful += row.succeeded ? row.count : 0;
  }
  const count = rows.reduce((sum, row) => sum + row.count, 0);
  return {
    schemaVersion: 1,
    signerBytes: ML_DSA_44_SLOT,
    wireLimit: CAP_12K,
    sampleCommit: "22e6c9e",
    selection:
      "Top ten Helius LaserStream slots from 486298511 through 486439999 by direct Token-2022-attributed modeled over-12-KiB rows, descending count then ascending slot.",
    source:
      "Finalized public mainnet RPC blocks decoded with the SolPQ TxV2 model.",
    scope:
      "Each observation has a direct Token-2022 instruction and modeled wire size over 12,288 bytes. Program attribution overlaps and cannot assign causal responsibility.",
    slots: pins,
    over12288: count,
    mixed: {
      scope:
        "Keep message bytes and all signers fixed. Each remaining Ed25519 slot costs 65 bytes. Balance scenarios apply to non-payers only and overlap.",
      newlyFundedFit,
      zeroPreBalanceFit,
      capacity: [...capacity]
        .map(([key, count]) => {
          const [signers, maxPQ] = JSON.parse(key) as [number, number];
          return { signers, maxPQ, count };
        })
        .sort((a, b) => a.signers - b.signers || a.maxPQ - b.maxPQ),
    },
    signerCounts: [...signerCounts]
      .sort(([a], [b]) => a - b)
      .map(([signers, count]) => ({
        signers,
        count,
        successful: successfulBySigner.get(signers) ?? 0,
      })),
    firstTokenInstruction: [...tagCounts]
      .sort(([a], [b]) => a - b)
      .map(([tag, count]) => ({ tag, count })),
    outcomes: { successful, failed: count - successful },
  };
}

function observe(slot: number, block: Block) {
  let total = 0;
  const rows: Observation[] = [];
  for (const [index, raw] of block.transactions.entries()) {
    const tx = transactionInput(raw, slot);
    const measured = measureTx(index, tx, "instructions");
    if (
      !measured ||
      !measured.programs.includes("Token-2022") ||
      measured.sizes.all === null
    )
      continue;
    total++;
    if (measured.sizes.all <= CAP_12K) continue;
    const first = firstTokenTag(tx);
    assert.notEqual(
      first,
      undefined,
      "Token-2022 program without instruction tag",
    );
    rows.push({
      slot,
      count: 1,
      signers: measured.signers,
      messageBytes: measured.messageBytes!,
      oneOff: measured.oneOffSigners,
      unfunded: measured.unfundedSigners,
      tag: first,
      succeeded: measured.succeeded,
    });
  }
  return { rows, total };
}

export async function readWithBackoff(
  request: () => Promise<Response>,
  wait: (ms: number) => Promise<void> = sleep,
) {
  for (let attempt = 0; ; attempt++) {
    const response = await request();
    if (response.ok) return response;
    await response.body?.cancel();
    if (attempt >= 3 || (response.status !== 429 && response.status < 500))
      throw Error("public RPC HTTP " + response.status);
    const header = response.headers.get("retry-after")?.trim() ?? "";
    const requested = /^\d+$/.test(header)
      ? Number(header) * 1000
      : Date.parse(header) - Date.now();
    const delay = Math.max(3000 * 2 ** attempt, requested || 0);
    if (delay > 60000)
      throw Error("Public RPC requested a longer pause. Retry later.");
    await wait(delay);
  }
}

export async function publicBlock(slot: number): Promise<Block> {
  const response = await readWithBackoff(() =>
    fetch("https://api.mainnet-beta.solana.com", {
      redirect: "error",
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        jsonrpc: "2.0",
        id: slot,
        method: "getBlock",
        params: [
          slot,
          {
            commitment: "finalized",
            encoding: "base64",
            maxSupportedTransactionVersion: 1,
            transactionDetails: "full",
            rewards: false,
          },
        ],
      }),
      signal: AbortSignal.timeout(20000),
    }),
  );
  const envelope = (await response.json()) as {
    id?: number;
    error?: { message?: string };
    result?: Block;
  };
  assert.equal(envelope.id, slot, "public RPC ID");
  assert(!envelope.error, "public RPC error " + envelope.error?.message);
  assert(
    envelope.result &&
      typeof envelope.result.blockhash === "string" &&
      Array.isArray(envelope.result.transactions),
    "invalid public block",
  );
  return envelope.result;
}

async function main() {
  const { values, positionals } = parseArgs({
    options: { fetch: { type: "boolean" } },
    allowPositionals: true,
  });
  assert(positionals.length <= 1, "Use one directory or --fetch");
  assert(!(values.fetch && positionals[0]), "Choose a directory or --fetch");
  const rows: Observation[] = [];
  const pins: { slot: number; blockhash: string }[] = [];
  for (const pin of PEAK_SLOTS) {
    const { slot } = pin;
    if (values.fetch && pins.length) await sleep(3000);
    const block = values.fetch
      ? await publicBlock(slot)
      : (JSON.parse(
          readFileSync(
            `${positionals[0] ?? "out/token-peaks"}/${slot}.json`,
            "utf8",
          ),
        ) as Block);
    assert.equal(block.blockhash, pin.blockhash, "unexpected finalized block");
    const { rows: observations, total } = observe(slot, block);
    assert.equal(total, pin.measured, "direct Token-2022 count");
    assert.equal(
      observations.length,
      pin.oversized,
      "published peak count at slot " + slot,
    );
    rows.push(...observations);
    pins.push(pin);
  }
  const report = summarizePeak(rows, pins);
  assert.equal(report.over12288, 1763, "published top-ten overflow count");
  assert.equal(
    report.signerCounts.find((row) => row.signers === 12)?.count,
    1596,
    "published twelve-signer count",
  );
  assert.equal(report.outcomes.failed, 730, "published failed count");
  console.log(JSON.stringify(report, null, 2));
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
