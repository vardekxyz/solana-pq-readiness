import { authorize } from "./budget.ts";
import { DatabaseSync } from "node:sqlite";
import { mkdirSync } from "node:fs";
import { resolveEndpoint, streamBlocks } from "./laserstream.ts";
import { summarizeSlot } from "./slot.ts";
import { redact } from "./rpc.ts";

async function main() {
  const blocks = Number(process.argv[2] ?? 3);
  if (!Number.isSafeInteger(blocks) || blocks < 1 || blocks > 100000)
    throw Error("Expected 1–100000 blocks");
  mkdirSync("out", { recursive: true });
  const db = new DatabaseSync("out/mainnet.sqlite");
  try {
    db.exec(
      "PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS slots(slot INTEGER PRIMARY KEY,time INTEGER NOT NULL, result TEXT NOT NULL); CREATE INDEX IF NOT EXISTS byTime ON slots(time)",
    );
    const checkOnly = process.argv[3] === "--check-budget";
    if (process.argv.length > 4 || (process.argv[3] && !checkOnly))
      throw Error("Unexpected collector argument");
    await authorize(db, blocks, checkOnly);
    if (checkOnly) return;
    const add = db.prepare("INSERT OR IGNORE INTO slots VALUES(?,?,?)");
    await streamBlocks({
      blocks,
      endpoint: resolveEndpoint(process.env.LASERSTREAM_REGION ?? "fra"),
      commitment: "finalized",
      timeoutMs: 60000 + blocks * 2000,
      onBlock(block, i) {
        const r = summarizeSlot(block);
        add.run(r.slot, r.time, JSON.stringify(r));
        if (i === 1 || i % 100 === 0 || i === blocks)
          console.log(i, r.slot, r.nonVotes, r.observedCu, r.missingCu);
      },
    });
    db.exec(
      "DELETE FROM slots WHERE time <= (SELECT max(time) FROM slots) - 604800",
    );
  } finally {
    db.close();
  }
}
main().catch((e) => {
  console.error(redact(String(e)));
  process.exitCode = 1;
});
