import { ML_DSA_44_SLOT, CAP_12K } from "./scenarios.ts";
import type { Evidence } from "./forensic-input.ts";

type Row = Evidence["overs"][number];

type SignatureSlotLowerBound = {
  bySlots: { slots: number; count: number }[];
  impossibleRetainingOne: number;
};

function signatureSlotLowerBound(rows: Row[]): SignatureSlotLowerBound {
  const counts = new Map<number, number>();
  let impossibleRetainingOne = 0;
  for (const row of rows) {
    const slots = Math.ceil((row.pqBytes - CAP_12K) / ML_DSA_44_SLOT);
    if (slots >= row.signers) {
      impossibleRetainingOne++;
      continue;
    }
    counts.set(slots, (counts.get(slots) ?? 0) + 1);
  }
  return {
    bySlots: [...counts]
      .sort(([a], [b]) => a - b)
      .map(([slots, count]) => ({ slots, count })),
    impossibleRetainingOne,
  };
}

function group(rows: Row[]) {
  const n = (predicate: (r: Row) => boolean) => rows.filter(predicate).length;
  const candidate = (r: Row) => r.success && r.created > 0;
  const fits = (r: Row) =>
    candidate(r) && r.pqBytes - r.created * ML_DSA_44_SLOT <= CAP_12K;
  const sizes = rows.map((r) => r.pqBytes - CAP_12K).sort((a, b) => a - b);
  const quantile = (p: number) => sizes[Math.ceil(p * rows.length) - 1] ?? null;
  return {
    count: rows.length,
    successful: n((r) => r.success),
    lookup: n((r) => r.alt > 0),
    directCreate: n((r) => r.createCalls > 0),
    creationCandidate: n(candidate),
    candidateWithinLimit: n(fits),
    candidateStillOver: n((r) => candidate(r) && !fits(r)),
    createdMintWithinLimit: n((r) => fits(r) && r.createdMint > 0),
    balanceOnly: n((r) => r.success && r.oneOff > 0 && !r.created),
    noCandidate: n((r) => !candidate(r)),
    oneSlotWouldFit: n((r) => r.pqBytes - ML_DSA_44_SLOT <= CAP_12K),
    signatureSlotLowerBound: signatureSlotLowerBound(rows),
    excessBytes: { p50: quantile(0.5), p95: quantile(0.95), max: quantile(1) },
  };
}
function pattern(tags: number[]) {
  for (const [name, unit] of [
    ["Burn + CloseAccount", [8, 9]],
    ["BurnChecked + CloseAccount", [15, 9]],
    ["TransferChecked + CloseAccount", [12, 9]],
    ["Two transfers + CloseAccount", [3, 3, 9]],
    ["Transfer only", [3]],
    ["CloseAccount only", [9]],
  ] as const) {
    if (
      tags.length % unit.length === 0 &&
      tags.every((tag, i) => tag === unit[i % unit.length])
    )
      return name;
  }
  return "Other sequences";
}
export function summarizeOverflows(rows: Row[]) {
  const patterns = new Map<string, number>();
  const families = new Map<string, Row[]>();
  for (const r of rows) {
    if (
      ![
        r.pqBytes,
        r.signers,
        r.alt,
        r.oneOff,
        r.created,
        r.createdMint,
        r.instructions,
        r.createCalls,
      ].every((n) => Number.isSafeInteger(n) && n >= 0) ||
      r.pqBytes <= CAP_12K ||
      r.signers < 1 ||
      r.pqBytes <= r.signers * ML_DSA_44_SLOT ||
      r.created > r.oneOff ||
      r.oneOff >= r.signers ||
      r.createdMint > r.created ||
      r.created > r.createCalls ||
      typeof r.success !== "boolean" ||
      !r.tokenTags.every((t) => Number.isInteger(t) && t >= -1 && t <= 255)
    )
      throw Error("Invalid overflow observation");
    if (r.tokenTags.length) {
      const family = pattern(r.tokenTags);
      const members = families.get(family) ?? [];
      members.push(r);
      families.set(family, members);
      const key = r.tokenTags.join(",");
      patterns.set(key, (patterns.get(key) ?? 0) + 1);
    }
  }
  return {
    ...group(rows),
    bySigners: [...new Set(rows.map((r) => r.signers))]
      .sort((a, b) => a - b)
      .map((signers) => ({
        signers,
        ...group(rows.filter((r) => r.signers === signers)),
      })),
    families: [...families]
      .map(([name, members]) => ({
        name,
        count: members.length,
        successful: members.filter((r) => r.success).length,
        fourPlus: members.filter((r) => r.signers >= 4).length,
        signatureSlotLowerBound: signatureSlotLowerBound(members),
      }))
      .sort((a, b) => b.count - a.count),
    tokenPatterns: [...patterns]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], "en"))
      .slice(0, 10)
      .map(([pattern, count]) => ({
        tags: pattern.split(",").map(Number),
        count,
      })),
    withInitializeMint: rows.filter((r) =>
      r.tokenTags.some((t) => t === 0 || t === 20),
    ).length,
    withCheckedTransferAndClose: rows.filter(
      (r) => r.tokenTags.includes(12) && r.tokenTags.includes(9),
    ).length,
  };
}
