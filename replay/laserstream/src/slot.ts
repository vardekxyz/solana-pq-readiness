import { measureTx, CAP_8K, CAP_12K } from "./model.ts";
import { packSlot, type PackingRow } from "./packing.ts";
import type { SampledBlock } from "./rpc.ts";

export function emptyCounts() {
  return { measured: 0, over8192: 0, over12288: 0 };
}
export function summarizeSlot(block: SampledBlock) {
  if (
    !Number.isSafeInteger(block.slot) ||
    block.slot <= 0 ||
    block.blockTime === null ||
    !Number.isSafeInteger(block.blockTime) ||
    block.blockTime <= 0
  )
    throw Error("Invalid slot or time");
  const totals = {
    ...emptyCounts(),
    votes: 0,
    nonVotes: 0,
    failed: 0,
    altTransactions: 0,
    altAddresses: 0,
    multiSigner: 0,
    signers: 0,
    missingCu: 0,
    observedCu: 0,
  };
  const programs: Record<string, ReturnType<typeof emptyCounts>> = {};
  const rows: PackingRow[] = [];
  for (const [i, input] of block.txs.entries()) {
    const r = measureTx(i, input, "instructions");
    if (!r) {
      totals.votes++;
      continue;
    }
    const cu = input.meta.computeUnitsConsumed ?? null;
    const pqBytes = r.sizes.all;
    rows.push({
      signature: r.signature,
      cu,
      originalBytes: r.originalBytes,
      pqBytes,
    });
    totals.nonVotes++;
    totals.signers += r.signers;
    totals.multiSigner += Number(r.signers > 1);
    totals.failed += Number(!r.succeeded);
    totals.altTransactions += Number(r.altAddressesInlined > 0);
    totals.altAddresses += r.altAddressesInlined;
    totals.missingCu += Number(cu === null);
    totals.observedCu += cu ?? 0;
    if (pqBytes === null) continue;
    for (const c of [
      totals,
      ...r.programs.map((name) => (programs[name] ??= emptyCounts())),
    ]) {
      c.measured++;
      c.over8192 += Number(pqBytes > CAP_8K);
      c.over12288 += Number(pqBytes > CAP_12K);
    }
  }
  return {
    slot: block.slot,
    time: block.blockTime,
    ...totals,
    programs,
    scenarios: packSlot(rows),
  };
}
export type SlotResult = ReturnType<typeof summarizeSlot>;
