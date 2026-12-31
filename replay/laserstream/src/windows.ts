import { emptyCounts, type SlotResult } from "./slot.ts";
import { PACKING_MODEL } from "./packing.ts";
import { ML_DSA_44_SLOT } from "./scenarios.ts";
const iso = (s: number) => new Date(s * 1000).toISOString();
function accumulator(end: number) {
  const minutes = new Set<number>();
  const totals = {
    ...emptyCounts(),
    blocks: 0,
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
  const programs = new Map<string, ReturnType<typeof emptyCounts>>();
  let firstSlot = Infinity,
    lastSlot = 0,
    firstTime = Infinity,
    lastTime = 0,
    peak: SlotResult | undefined;
  const scenarios = new Map<number, SlotResult["scenarios"][number]>();
  return {
    add(r: SlotResult) {
      minutes.add(Math.floor((end - r.time) / 60));
      firstSlot = Math.min(firstSlot, r.slot);
      lastSlot = Math.max(lastSlot, r.slot);
      firstTime = Math.min(firstTime, r.time);
      lastTime = Math.max(lastTime, r.time);
      if (!peak || peak.observedCu < r.observedCu) peak = r;
      for (const key of Object.keys(totals) as (keyof typeof totals)[])
        totals[key] += key === "blocks" ? 1 : r[key];
      for (const [name, p] of Object.entries(r.programs)) {
        const c = programs.get(name) ?? emptyCounts();
        c.measured += p.measured;
        c.over8192 += p.over8192;
        c.over12288 += p.over12288;
        programs.set(name, c);
      }
      for (const s of r.scenarios) {
        const sum = scenarios.get(s.adoption);
        if (!sum) scenarios.set(s.adoption, { ...s });
        else
          for (const key of Object.keys(s) as (keyof typeof s)[])
            if (key !== "adoption") sum[key] += s[key];
      }
    },
    finish() {
      if (!peak) throw Error("No finalized observations");
      return {
        ...totals,
        firstSlot,
        lastSlot,
        firstTime: iso(firstTime),
        lastTime: iso(lastTime),
        observedMinutes: minutes.size,
        unsampledSlotNumbers: lastSlot - firstSlot + 1 - totals.blocks,
        peak: {
          slot: peak.slot,
          observedCu: peak.observedCu,
          scenarios: peak.scenarios,
        },
        scenarios: [...scenarios.values()],
        programs: [...programs]
          .map(([name, value]) => ({ name, ...value }))
          .sort(
            (a, b) =>
              b.over8192 - a.over8192 ||
              b.measured - a.measured ||
              a.name.localeCompare(b.name),
          ),
      };
    },
  };
}

// The journal's primary key deduplicates replayed slots. Iterate in slot order.
export function snapshot(rows: Iterable<SlotResult>, end: number) {
  const day = accumulator(end),
    week = accumulator(end);
  const slots = [];
  let previous = -1;
  for (const row of rows) {
    if (row.slot <= previous)
      throw Error("Expected unique slots in increasing order");
    previous = row.slot;
    if (row.time > end || row.time <= end - 7 * 86400) continue;
    week.add(row);
    if (row.time > end - 86400) day.add(row);
    const {
      slot,
      time,
      measured,
      over8192,
      over12288,
      observedCu,
      signers,
      multiSigner,
      altAddresses,
      missingCu,
      nonVotes,
    } = row;
    const scenario = row.scenarios.at(-1)!;
    slots.push({
      slot,
      time,
      nonVotes,
      measured,
      over8192,
      over12288,
      observedCu,
      missingCu,
      signers,
      multiSigner,
      altAddresses,
      originalShreds: scenario.originalShreds,
      modeledShreds: scenario.modeledShreds,
    });
    if (slots.length > 1000) slots.shift();
  }
  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    source: "Helius LaserStream",
    attribution:
      "Powered by Helius LaserStream. Data access provided by Helius.",
    cluster: "mainnet-beta",
    commitment: "finalized",
    windowEnd: iso(end),
    model: {
      ...PACKING_MODEL,
      signerBytes: ML_DSA_44_SLOT,
      scope:
        "Non-vote transactions including execution failures. All signers use ML-DSA-44 in adopted transactions. Overflow excludes unencodable rows.",
      programs:
        "Known top-level program IDs counted once per transaction, overlapping.",
      packing:
        "Nested signature hash samples in observed order. Consumed execution CU proxy, no additional verification or contention. Data shreds before caps, no parity or FEC padding.",
      coverage:
        "Sampled blocks only. observedMinutes counts distinct 60-second bins with a block, working backward from windowEnd. The latest 1000 slot summaries are included. Slot number gaps can include skipped slots.",
    },
    windows: { day: day.finish(), week: week.finish() },
    slots,
  };
}
