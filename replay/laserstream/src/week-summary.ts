import { emptyCounts } from "./slot.ts";
import { buckets, targets, type StudyBlock } from "./week-model.ts";

const iso = (time: number) => new Date(time * 1000).toISOString().slice(0, 10);
// Compare paired packings of each identical block. A larger wire cap can
// admit an early large transaction and displace several later small ones.
export function comparePacking(rows: StudyBlock[]) {
  return [10, 25, 50, 100].map((adoption, i) => {
    let more = 0,
      fewer = 0,
      equal = 0;
    const constrained = [];
    for (const row of rows) {
      const s = row.packing[i];
      if (
        row.packing.length !== 4 ||
        s.adoption !== adoption ||
        Object.values(s).some(
          (value) => !Number.isSafeInteger(value) || value < 0,
        )
      )
        throw Error("Invalid packing at " + row.slot);
      if (s.missingCu || row.missingCu) throw Error("Missing execution costs");
      const eligible = row.nonVotes - s.unencodable;
      if (
        s.over12288 > s.over8192 ||
        s.over8192 + s.byteLimited8 + s.cuLimited8 + s.packed8 !== eligible ||
        s.over12288 + s.byteLimited12 + s.cuLimited12 + s.packed12 !== eligible
      )
        throw Error("Packing totals disagree at " + row.slot);
      const delta = s.packed12 - s.packed8;
      if (delta > 0) more++;
      else if (delta < 0) fewer++;
      else equal++;
      if (s.byteLimited8 || s.byteLimited12 || s.cuLimited8 || s.cuLimited12) {
        constrained.push({
          slot: row.slot,
          wireGain: s.over8192 - s.over12288,
          packed8: s.packed8,
          packed12: s.packed12,
          byteLimited8: s.byteLimited8,
          byteLimited12: s.byteLimited12,
          cuLimited8: s.cuLimited8,
          cuLimited12: s.cuLimited12,
        });
      }
    }
    constrained.sort(
      (a, b) =>
        a.packed12 - a.packed8 - (b.packed12 - b.packed8) || a.slot - b.slot,
    );
    return { adoption, more, equal, fewer, constrained };
  });
}

export function aggregate(rows: StudyBlock[]) {
  const groups: Record<string, ReturnType<typeof emptyCounts>> = {};
  const curve = Array<number>(17).fill(0);
  let nonVotes = 0,
    unencodable = 0,
    missingCu = 0,
    cu = 0;
  const packing = rows[0].packing.map((s) => ({ ...s }));
  for (const [index, row] of rows.entries()) {
    nonVotes += row.nonVotes;
    unencodable += row.unencodable;
    missingCu += row.missingCu;
    cu += row.cu;
    if (
      row.curve.length !== curve.length ||
      row.nonVotes !== row.unencodable + (row.groups.all?.measured ?? 0) ||
      row.curve[0] !== (row.groups.all?.over8192 ?? 0) ||
      row.curve[8] !== (row.groups.all?.over12288 ?? 0)
    )
      throw Error("Invalid measurements at " + row.slot);
    row.curve.forEach((value, i) => (curve[i] += value));
    for (const [name, counts] of Object.entries(row.groups)) {
      const c = (groups[name] ??= emptyCounts());
      c.measured += counts.measured;
      c.over8192 += counts.over8192;
      c.over12288 += counts.over12288;
    }
    if (index)
      row.packing.forEach((s, i) => {
        if (s.adoption !== packing[i].adoption)
          throw Error("Inconsistent adoption scenarios");
        for (const k of Object.keys(s) as (keyof typeof s)[])
          if (k !== "adoption") packing[i][k] += s[k];
      });
  }
  return {
    blocks: rows.length,
    nonVotes,
    unencodable,
    missingCu,
    cu,
    groups,
    curve,
    packing,
    packingOutcomes: comparePacking(rows),
  };
}
export function study(
  start: string,
  bounds: number[],
  load: (slot: number) => StudyBlock | { unavailable: true; slot: number },
) {
  if (bounds.length !== 8) throw Error("Expected eight UTC boundaries");
  const time = Date.parse(start + "T00:00:00Z") / 1000;
  const rows: StudyBlock[] = [],
    unavailable: number[] = [];
  const days = bounds.slice(0, -1).map((lo, i) => {
    const date = iso(time + i * 86400);
    const samples: StudyBlock[] = [];
    for (const slot of targets(lo, bounds[i + 1])) {
      const row = load(slot);
      if (row.slot !== slot) throw Error("Slot identity mismatch");
      if ("unavailable" in row) {
        unavailable.push(slot);
        continue;
      }
      if (iso(row.time) !== date) throw Error("Unexpected date at " + slot);
      samples.push(row);
    }
    if (samples.length < buckets * 0.95)
      throw Error("Insufficient samples on " + date);
    rows.push(...samples);
    const total = aggregate(samples);
    return { date, blocks: total.blocks, ...total.groups.all };
  });
  const total = aggregate(rows);
  if (total.missingCu) throw Error("Missing execution costs");
  const sorted = [...rows].sort((a, b) => b.cu - a.cu || a.slot - b.slot);
  const high = sorted.slice(0, Math.ceil(rows.length / 10));
  const top = aggregate(high);
  const result = {
    schemaVersion: 1,
    source: "Helius JSON-RPC",
    cluster: "mainnet-beta",
    commitment: "finalized",
    start,
    endExclusive: iso(time + 7 * 86400),
    planned: 7 * buckets,
    unavailable,
    bounds,
    days,
    methodology: {
      selection:
        "Midpoint slot of each of 1440 equal slot intervals per UTC day. Unavailable targets excluded without replacement.",
      scope:
        "Encodable non-vote transactions including execution failures. Overflows are modeled. Every signer uses ML-DSA-44 unless a model group specifies otherwise.",
      programs:
        "Tracked top-level program groups, once per transaction, overlapping.",
      curve:
        "Counts strictly over each wire limit from 8192 through 16384 bytes in 512-byte steps.",
      highLoad:
        "Top tenth of sampled blocks by non-vote execution CU, ties by ascending slot.",
      packing:
        "Paired, observed-order packing per sampled block with 5 MiB, 56 bytes overhead per row and 100M execution CU. Skip rows over the wire cap, then check CU before bytes. The constrained list includes all slots with budget drops under either cap. No extra verification cost, contention or elapsed time modeled.",
      slots: "/mainnet-week-slots.csv",
    },
    ...total,
    highLoad: { ...top, minCu: high.at(-1)!.cu, maxCu: high[0].cu },
  };
  return { result, rows };
}
