import { DatabaseSync } from "node:sqlite";
import { readFileSync, writeFileSync, renameSync } from "node:fs";
import { createHash } from "node:crypto";
import { authorize, rpcBatchSize } from "./budget.ts";
import { getBlock } from "./rpc.ts";
import {
  decodeWireTransaction,
  rebuildV2Message,
  type MessageParts,
} from "./wire.ts";
import { isVote, ML_DSA_44_SLOT, CAP_8K, CAP_12K } from "./model.ts";
import { summarizeSlot, type SlotResult } from "./slot.ts";

type Row = MessageParts & {
  message: number;
  wire: number;
  original: number;
  signerSlots: number;
};
function summarize(rows: Row[]) {
  if (!rows.length) throw Error("Empty cohort");
  const bytes = Object.fromEntries(
    (Object.keys(rows[0]) as (keyof Row)[]).map((k) => {
      const values = rows.map((r) => r[k]).sort((a, b) => a - b);
      return [
        k,
        {
          total: values.reduce((a, b) => a + b, 0),
          p50: values[Math.ceil(0.5 * values.length) - 1],
          p95: values[Math.ceil(0.95 * values.length) - 1],
        },
      ];
    }),
  );
  return {
    count: rows.length,
    over8192: rows.filter((r) => r.wire > CAP_8K).length,
    over12288: rows.filter((r) => r.wire > CAP_12K).length,
    bytes,
  };
}
async function run() {
  const ref = JSON.parse(readFileSync(process.argv[2], "utf8"));
  const slots: SlotResult[] = ref.slots;
  if (
    ref.schemaVersion !== 1 ||
    ref.source !== "Helius LaserStream" ||
    !Array.isArray(slots) ||
    ref.cluster !== "mainnet-beta" ||
    ref.commitment !== "finalized" ||
    slots.length !== 1000 ||
    slots.some(
      (s, i) =>
        !Number.isSafeInteger(s.slot) ||
        s.slot <= 0 ||
        s.slot !== slots[0].slot + i,
    )
  )
    throw Error("Expected 1,000 consecutive finalized slots");
  const db = new DatabaseSync("out/mainnet.sqlite");
  const rows: Row[] = [];
  let measured = 0;
  try {
    for (let i = 0; i < slots.length;) {
      const count = rpcBatchSize(slots.length - i);
      await authorize(db, count, false, "week");
      const end = i + count;
      while (i < end) {
        const batch = slots.slice(i, Math.min(i + 4, end));
        const blocks = await Promise.all(batch.map((r) => getBlock(r.slot)));
        for (const b of blocks) {
          if (!b) throw Error("Block unavailable");
          const expected = slots[i++],
            actual = summarizeSlot(b);
          for (const key of [
            "slot",
            "time",
            "nonVotes",
            "measured",
            "over8192",
            "over12288",
            "observedCu",
            "missingCu",
            "signers",
            "multiSigner",
            "altAddresses",
          ] as const) {
            if (expected[key] !== actual[key])
              throw Error("RPC mismatch: " + expected.slot + " " + key);
          }
          measured += actual.measured;
          for (const t of b.txs) {
            const d = decodeWireTransaction(t.raw, t.rpcVersion);
            if (d.numRequiredSignatures !== 2 || isVote(d)) continue;
            const signerSlots = 2 * ML_DSA_44_SLOT;
            const rebuilt = rebuildV2Message(
              d,
              [t.meta.loadedWritable, t.meta.loadedReadonly],
              (parts) => {
                const message = Object.values(parts).reduce((a, b) => a + b, 0);
                rows.push({
                  ...parts,
                  signerSlots,
                  message,
                  wire: message + signerSlots,
                  original: t.raw.length,
                });
              },
            );
            if (rebuilt.message === null)
              throw Error("Unencodable two-signer transaction");
          }
        }
      }
      console.log("Matched slots:", i);
    }
  } finally {
    db.close();
  }
  const result = {
    schemaVersion: 1,
    source: "Helius JSON-RPC",
    cluster: "mainnet-beta",
    commitment: "finalized",
    firstSlot: slots[0].slot,
    lastSlot: slots.at(-1)!.slot,
    firstTime: new Date(slots[0].time * 1000).toISOString(),
    lastTime: new Date(slots.at(-1)!.time * 1000).toISOString(),
    blocks: slots.length,
    slotRowsSha256: createHash("sha256")
      .update(JSON.stringify(slots))
      .digest("hex"),
    measured,
    methodology:
      "Finalized Helius LaserStream slots re-fetched over RPC. Two-signer non-votes, including failed executions. Original is observed wire size. Modeled TxV2 wire = two ML-DSA-44 slots plus rebuilt message. Framing includes lifetime and config. Nearest-rank percentiles are marginal and cannot be summed.",
    all: summarize(rows),
    lookup: summarize(rows.filter((r) => r.loadedKeys > 0)),
    static: summarize(rows.filter((r) => !r.loadedKeys)),
  };
  writeFileSync(
    "out/byte-study.json.tmp",
    JSON.stringify(result, null, 2) + "\n",
  );
  renameSync("out/byte-study.json.tmp", "out/byte-study.json");
}
run().catch((e) => {
  console.error(
    /^(RPC mismatch:|Empty cohort|Block unavailable|Unencodable two-signer|Message byte accounting)/.test(
      e.message,
    )
      ? e.message
      : "Study stopped. Check local budget, snapshot and RPC availability.",
  );
  process.exitCode = 1;
});
