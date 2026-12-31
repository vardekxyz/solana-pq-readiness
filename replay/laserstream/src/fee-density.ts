import { CAP_12K, CAP_8K } from "./scenarios.ts";
import { PACKING_MODEL } from "./packing.ts";

/** A fee observed in a non-vote transaction, in its original block order. */
export interface FeeDensityRow {
  /** FNV-1a(signature) mod 100, computed by the collector. */
  bucket: number;
  originalBytes: number;
  pqBytes: number;
  cu: number;
  /** Total transaction fee paid in lamports; Jito tips are not part of this value. */
  fee: number;
  /** All transaction signatures, including precompile charges. */
  signatures: number;
}

export interface FeeDensityBlock {
  slot: number;
  fees: readonly FeeDensityRow[];
}

export interface FeeDensityExcluded {
  overCap: number;
  cuLimited: number;
  byteLimited: number;
}

/** Integer totals for one cap across all independently packed observed blocks. */
export interface FeeDensityTotals {
  packed: number;
  /** Fee less the leader's half of the 5,000-lamport per-signature base fee. */
  leaderLamports: number;
  packedBytes: number;
  packedCu: number;
  /** Packed transactions whose observed fee was below the 5,000-lamport signature base fee. */
  feeTooLow: number;
  excluded: FeeDensityExcluded;
  /** Leader-fee proxy attributed to each mutually exclusive packing exclusion. */
  excludedLamports: FeeDensityExcluded;
}

export interface FeeDensityBaseline extends FeeDensityTotals {
  cap: typeof CAP_8K | typeof CAP_12K;
}

export interface FeeDensityScenario {
  adoption: 10 | 25 | 50 | 100;
  cap: typeof CAP_8K | typeof CAP_12K;
  modeled: FeeDensityTotals;
  baseline: FeeDensityTotals;
  /** Modeled packed total minus the paired original-wire packed total. */
  packedDelta: number;
  leaderLamportsDelta: number;
  packedBytesDelta: number;
  packedCuDelta: number;
}

export interface FeeDensityReport {
  blocks: number;
  rows: number;
  /** Rows whose fee was below 5,000 lamports per signature. */
  observedFeeTooLow: number;
  /** The original-wire results, separately packed for each cap. */
  baseline: FeeDensityBaseline[];
  scenarios: FeeDensityScenario[];
}

const ADOPTIONS = [10, 25, 50, 100] as const;
const CAPS = [CAP_8K, CAP_12K] as const;
const LEADER_BASE_FEE_PER_SIGNATURE = 2_500;
const MINIMUM_BASE_FEE_PER_SIGNATURE = 5_000;

function emptyTotals(): FeeDensityTotals {
  return {
    packed: 0,
    leaderLamports: 0,
    packedBytes: 0,
    packedCu: 0,
    feeTooLow: 0,
    excluded: { overCap: 0, cuLimited: 0, byteLimited: 0 },
    excludedLamports: { overCap: 0, cuLimited: 0, byteLimited: 0 },
  };
}

function add(a: number, b: number): number {
  const total = a + b;
  if (!Number.isSafeInteger(total))
    throw new Error("Fee density total exceeds safe integer");
  return total;
}

function validate(blocks: readonly FeeDensityBlock[]) {
  const slots = new Set<number>();
  for (const block of blocks) {
    if (
      !Number.isSafeInteger(block.slot) ||
      block.slot < 0 ||
      slots.has(block.slot)
    )
      throw new Error("Invalid or duplicate fee-density slot");
    slots.add(block.slot);
    for (const row of block.fees) {
      for (const value of [
        row.bucket,
        row.originalBytes,
        row.pqBytes,
        row.cu,
        row.fee,
        row.signatures,
      ])
        if (!Number.isSafeInteger(value))
          throw new Error("Invalid fee-density row");
      if (
        row.bucket < 0 ||
        row.bucket >= 100 ||
        row.originalBytes <= 0 ||
        row.pqBytes <= 0 ||
        row.cu < 0 ||
        row.fee < 0 ||
        row.signatures < 0
      )
        throw new Error("Invalid fee-density row");
    }
  }
}

function leaderLamports(row: FeeDensityRow): {
  lamports: number;
  tooLow: boolean;
} {
  const leaderBaseShare = row.signatures * LEADER_BASE_FEE_PER_SIGNATURE;
  const tooLow = row.fee < row.signatures * MINIMUM_BASE_FEE_PER_SIGNATURE;
  return { lamports: Math.max(0, row.fee - leaderBaseShare), tooLow };
}

function pack(
  rows: readonly FeeDensityRow[],
  cap: number,
  adoption: number | null,
): FeeDensityTotals {
  const totals = emptyTotals();
  for (const row of rows) {
    const wire =
      adoption !== null && row.bucket < adoption
        ? row.pqBytes
        : row.originalBytes;
    const fee = leaderLamports(row);
    if (wire > cap) {
      totals.excluded.overCap++;
      totals.excludedLamports.overCap = add(
        totals.excludedLamports.overCap,
        fee.lamports,
      );
      continue;
    }
    const size = wire + PACKING_MODEL.entryBytes;
    // Keep this ordering identical to packSlot: CU wins a simultaneous rejection.
    if (totals.packedCu + row.cu > PACKING_MODEL.cuLimit) {
      totals.excluded.cuLimited++;
      totals.excludedLamports.cuLimited = add(
        totals.excludedLamports.cuLimited,
        fee.lamports,
      );
      continue;
    }
    if (totals.packedBytes + size > PACKING_MODEL.byteLimit) {
      totals.excluded.byteLimited++;
      totals.excludedLamports.byteLimited = add(
        totals.excludedLamports.byteLimited,
        fee.lamports,
      );
      continue;
    }
    totals.packed++;
    totals.packedBytes = add(totals.packedBytes, size);
    totals.packedCu = add(totals.packedCu, row.cu);
    totals.leaderLamports = add(totals.leaderLamports, fee.lamports);
    totals.feeTooLow += Number(fee.tooLow);
  }
  return totals;
}

function combine(into: FeeDensityTotals, from: FeeDensityTotals) {
  into.packed = add(into.packed, from.packed);
  into.leaderLamports = add(into.leaderLamports, from.leaderLamports);
  into.packedBytes = add(into.packedBytes, from.packedBytes);
  into.packedCu = add(into.packedCu, from.packedCu);
  into.feeTooLow = add(into.feeTooLow, from.feeTooLow);
  into.excluded.overCap = add(into.excluded.overCap, from.excluded.overCap);
  into.excluded.cuLimited = add(
    into.excluded.cuLimited,
    from.excluded.cuLimited,
  );
  into.excluded.byteLimited = add(
    into.excluded.byteLimited,
    from.excluded.byteLimited,
  );
  into.excludedLamports.overCap = add(
    into.excludedLamports.overCap,
    from.excludedLamports.overCap,
  );
  into.excludedLamports.cuLimited = add(
    into.excludedLamports.cuLimited,
    from.excludedLamports.cuLimited,
  );
  into.excludedLamports.byteLimited = add(
    into.excludedLamports.byteLimited,
    from.excludedLamports.byteLimited,
  );
}

/**
 * Packs every block in observed transaction order. The baseline uses original wires;
 * each scenario replaces only rows in its precomputed nested bucket cohort. This is
 * a fee-density attribution model, not a fee quote: observed fees remain attached to
 * the transaction and external tips never enter the input fee field.
 */
export function aggregateFeeDensity(
  blocks: readonly FeeDensityBlock[],
): FeeDensityReport {
  validate(blocks);
  const baseline = CAPS.map((cap) => ({ cap, ...emptyTotals() }));
  const scenarios = ADOPTIONS.flatMap((adoption) =>
    CAPS.map((cap) => ({
      adoption,
      cap,
      modeled: emptyTotals(),
      baseline: emptyTotals(),
    })),
  );
  let rows = 0;
  let observedFeeTooLow = 0;
  for (const block of blocks) {
    rows = add(rows, block.fees.length);
    for (const row of block.fees)
      observedFeeTooLow = add(
        observedFeeTooLow,
        Number(leaderLamports(row).tooLow),
      );
    for (const total of baseline)
      combine(total, pack(block.fees, total.cap, null));
    for (const scenario of scenarios) {
      combine(
        scenario.modeled,
        pack(block.fees, scenario.cap, scenario.adoption),
      );
    }
  }
  for (const scenario of scenarios) {
    const paired = baseline.find((total) => total.cap === scenario.cap)!;
    combine(scenario.baseline, paired);
  }
  return {
    blocks: blocks.length,
    rows,
    observedFeeTooLow,
    baseline,
    scenarios: scenarios.map((scenario) => ({
      ...scenario,
      packedDelta: scenario.modeled.packed - scenario.baseline.packed,
      leaderLamportsDelta:
        scenario.modeled.leaderLamports - scenario.baseline.leaderLamports,
      packedBytesDelta:
        scenario.modeled.packedBytes - scenario.baseline.packedBytes,
      packedCuDelta: scenario.modeled.packedCu - scenario.baseline.packedCu,
    })),
  };
}
