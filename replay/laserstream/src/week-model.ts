import { measureTx, SCENARIOS, type TxRow } from "./model.ts";
import type { SampledBlock } from "./rpc.ts";
import { emptyCounts } from "./slot.ts";
import { packSlot, type PackingRow } from "./packing.ts";

export const buckets = 1440;
export function targets(start: number, end: number) {
  if (
    !Number.isSafeInteger(start) ||
    start < 1 ||
    !Number.isSafeInteger(end) ||
    end - start < buckets
  )
    throw Error("Invalid day boundaries");
  return Array.from(
    { length: buckets },
    (_, i) => start + Math.floor(((i + 0.5) * (end - start)) / buckets),
  );
}

export function classify(r: TxRow) {
  const signer = r.signers < 4 ? String(r.signers) : "4+";
  const outcome = r.succeeded ? "success" : "failed";
  const lookup = r.altAddressesInlined ? "lookup" : "static";
  return [
    "all",
    outcome,
    lookup,
    "signers:" + signer,
    outcome + ":" + signer,
    lookup + ":" + signer,
    ...r.programs.map((p) => "program:" + p),
  ];
}
export function analyze(block: SampledBlock) {
  if (!block.blockTime || block.source !== "rpc")
    throw Error("Expected timestamped RPC block");
  const groups: Record<string, ReturnType<typeof emptyCounts>> = {};
  const curve = Array<number>(17).fill(0);
  const rows: PackingRow[] = [];
  let votes = 0,
    unencodable = 0,
    missingCu = 0,
    cu = 0;
  function add(name: string, size: number) {
    const c = (groups[name] ??= emptyCounts());
    c.measured++;
    c.over8192 += Number(size > 8192);
    c.over12288 += Number(size > 12288);
  }
  for (const [i, t] of block.txs.entries()) {
    const r = measureTx(i, t, "instructions");
    if (!r) {
      votes++;
      continue;
    }
    const cost = t.meta.computeUnitsConsumed ?? null;
    if (cost === null) missingCu++;
    else cu += cost;
    const size = r.sizes.all;
    rows.push({
      signature: r.signature,
      cu: cost,
      originalBytes: r.originalBytes,
      pqBytes: size,
    });
    if (size === null) {
      unencodable++;
      continue;
    }
    for (const name of classify(r)) add(name, size);
    for (const scenario of SCENARIOS)
      add("model:" + scenario, r.sizes[scenario]!);
    for (let i = 0; i < curve.length; i++)
      curve[i] += Number(size > 8192 + i * 512);
  }
  return {
    slot: block.slot,
    time: block.blockTime,
    nonVotes: rows.length,
    votes,
    unencodable,
    cu,
    missingCu,
    groups,
    curve,
    packing: packSlot(rows),
  };
}
export type StudyBlock = ReturnType<typeof analyze>;
