import { DatabaseSync } from "node:sqlite";
import { authorize, rpcBatchSize } from "./budget.ts";
import type { StudyBlock } from "./week-model.ts";
import { measureTx } from "./model.ts";
import { getBlock, type SampledBlock } from "./rpc.ts";
import { emptyCounts } from "./slot.ts";

export function programSigners(
  block: SampledBlock,
  program: string,
  expected: ReturnType<typeof emptyCounts>,
) {
  const counts = emptyCounts();
  const results: Record<
    string,
    ReturnType<typeof emptyCounts> & { successful: number }
  > = {};
  for (const [index, tx] of block.txs.entries()) {
    const r = measureTx(index, tx, "instructions");
    if (!r?.programs.includes(program) || r.sizes.all === null) continue;
    const key = String(r.signers);
    const group = (results[key] ??= { ...emptyCounts(), successful: 0 });
    group.successful += Number(r.succeeded);
    for (const c of [counts, group]) {
      c.measured++;
      c.over8192 += Number(r.sizes.all > 8192);
      c.over12288 += Number(r.sizes.all > 12288);
    }
  }
  if (
    counts.measured !== expected.measured ||
    counts.over8192 !== expected.over8192 ||
    counts.over12288 !== expected.over12288
  )
    throw Error("Program replay mismatch at " + block.slot);
  return results;
}

export async function replayProgram(rows: StudyBlock[], program: string) {
  const key = "program:" + program;
  const selected = rows.filter((row) => row.groups[key]?.measured);
  const db = new DatabaseSync("out/mainnet.sqlite");
  const signers: ReturnType<typeof programSigners> = {};
  try {
    for (const [i, row] of selected.entries()) {
      if (i % 250 === 0)
        await authorize(db, rpcBatchSize(selected.length - i), false, "week");
      const block = await getBlock(row.slot).catch(() => null);
      if (!block || block.blockTime !== row.time || block.slot !== row.slot)
        throw Error("Missing matching block at " + row.slot);
      for (const [n, c] of Object.entries(
        programSigners(block, program, row.groups[key]),
      )) {
        const total = (signers[n] ??= { ...emptyCounts(), successful: 0 });
        total.measured += c.measured;
        total.successful += c.successful;
        total.over8192 += c.over8192;
        total.over12288 += c.over12288;
      }
    }
  } finally {
    db.close();
  }
  return { program, blocks: selected.length, signers };
}
