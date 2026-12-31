import { createHash } from "node:crypto";
import { DatabaseSync } from "node:sqlite";
import { deepStrictEqual } from "node:assert";
import { authorize } from "./budget.ts";
import { getBlock, redact, rpcCall } from "./rpc.ts";
import { compareSlotCoverage } from "./slot-coverage.ts";
import { summarizeSlot } from "./slot.ts";

function bounds() {
  const args = process.argv.slice(2);
  if (!args.length) return undefined;
  if (args.length !== 2 || !args.every((value) => /^\d+$/.test(value)))
    throw Error("Usage: check-stream [first-slot last-slot]");
  const [firstSlot, lastSlot] = args.map(Number);
  if (!Number.isSafeInteger(firstSlot) || !Number.isSafeInteger(lastSlot))
    throw Error("Expected safe integer slot bounds");
  return { firstSlot, lastSlot };
}

async function check() {
  const db = new DatabaseSync("out/mainnet.sqlite", { readOnly: true });
  try {
    db.exec("BEGIN");
    const requested = bounds();
    const available = db
      .prepare("SELECT min(slot) AS firstSlot,max(slot) AS lastSlot FROM slots")
      .get() as { firstSlot: number | null; lastSlot: number | null };
    const firstSlot = requested?.firstSlot ?? available.firstSlot;
    const lastSlot = requested?.lastSlot ?? available.lastSlot;
    if (!firstSlot || !lastSlot) throw Error("No finalized slots");
    if (lastSlot - firstSlot + 1 > 500_000)
      throw Error("Requested range exceeds 500,000 slots");
    const selected = db
      .prepare("SELECT slot FROM slots WHERE slot>=? AND slot<=? ORDER BY slot")
      .all(firstSlot, lastSlot)
      .map((row) => Number(row.slot));
    if (!selected.length) throw Error("No finalized slots");
    await authorize(db, 5, true, "week");
    const peak = Number(
      db
        .prepare(
          "SELECT slot FROM slots WHERE slot>=? AND slot<=? ORDER BY json_extract(result,'$.observedCu') DESC,slot LIMIT 1",
        )
        .get(firstSlot, lastSlot)!
        .slot,
    );
    const lookup = db.prepare("SELECT result FROM slots WHERE slot=?");
    for (const slot of new Set([
      selected[0],
      selected[Math.floor(selected.length / 2)],
      selected.at(-1)!,
      peak,
    ])) {
      const b = await getBlock(slot);
      if (!b) throw Error("Block unavailable at " + slot);
      const r = summarizeSlot(b);
      deepStrictEqual(
        r,
        JSON.parse(String(lookup.get(slot)!.result)),
        "Aggregate mismatch at " + slot,
      );
      console.log(
        "Matched finalized slot",
        slot,
        r.nonVotes,
        "non-vote transactions, summary SHA-256",
        createHash("sha256").update(JSON.stringify(r)).digest("hex"),
      );
    }
    const returned = await rpcCall<number[]>("getBlocks", [
      firstSlot,
      lastSlot,
      { commitment: "finalized" },
    ]);
    console.log(
      "RPC response coverage:",
      JSON.stringify(compareSlotCoverage(selected, returned, firstSlot, lastSlot)),
    );
  } finally {
    db.close();
  }
}
check().catch((e) => {
  console.error(redact(String(e)));
  process.exitCode = 1;
});
