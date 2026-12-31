/**
 * Arithmetic lower bounds for splitting the already-pinned Token-2022 wires.
 * This is deliberately not an executable transaction-splitting plan.
 */
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import {
  CAP_8K,
  CAP_12K,
  ML_DSA_44_SLOT,
  type TxInput,
  type TxRow,
} from "./model.ts";
import { replayWindows } from "./token-recurrence.ts";
import { decodeWireTransaction } from "./wire.ts";

export type SplitFloor = { batches: number | null; impossible: boolean };

/** Greedily group top-level instructions into contiguous signature-only batches. */
export function splitFloor(
  signerCount: number,
  instructionAccounts: readonly (readonly number[])[],
  maximumPqSigners: number,
): SplitFloor {
  assert(
    Number.isSafeInteger(signerCount) && signerCount > 0,
    "invalid signer count",
  );
  assert(
    Number.isSafeInteger(maximumPqSigners) && maximumPqSigners > 0,
    "invalid signature floor",
  );
  let batches = 1;
  let current = new Set<number>([0]);
  for (const accounts of instructionAccounts) {
    const required = new Set<number>([0]);
    for (const index of accounts)
      if (Number.isInteger(index) && index >= 0 && index < signerCount)
        required.add(index);
    if (required.size > maximumPqSigners)
      return { batches: null, impossible: true };
    const merged = new Set([...current, ...required]);
    if (merged.size > maximumPqSigners) {
      batches++;
      current = required;
    } else current = merged;
  }
  return { batches, impossible: false };
}

export type SplitSummary = {
  transactions: number;
  impossible: number;
  batches: Record<string, number>;
  multiInstruction: number;
};
export function emptySummary(): SplitSummary {
  return { transactions: 0, impossible: 0, batches: {}, multiInstruction: 0 };
}

function applyFloor(
  targets: readonly SplitSummary[],
  result: SplitFloor,
  instructionCount: number,
) {
  for (const target of targets) {
    target.transactions++;
    target.multiInstruction += Number(instructionCount > 1);
    if (result.impossible) target.impossible++;
    else {
      const key = String(result.batches);
      target.batches[key] = (target.batches[key] ?? 0) + 1;
    }
  }
}

/** Accumulate one transaction and return the result for subgroup counts. */
export function recordFloor(
  target: SplitSummary,
  signerCount: number,
  instructionAccounts: readonly (readonly number[])[],
  maximumPqSigners: number,
) {
  const result = splitFloor(signerCount, instructionAccounts, maximumPqSigners);
  applyFloor([target], result, instructionAccounts.length);
  return result;
}

type Group = "top" | "peer";
type Cohort = {
  top: SplitSummary;
  peer: SplitSummary;
  bySigner: Record<string, SplitSummary>;
};
function cohort(): Cohort {
  return { top: emptySummary(), peer: emptySummary(), bySigner: {} };
}
function recordCohort(
  target: Cohort,
  group: Group,
  signerCount: number,
  result: SplitFloor,
  instructionCount: number,
) {
  const bySigner = (target.bySigner[String(signerCount)] ??= emptySummary());
  applyFloor([target[group], bySigner], result, instructionCount);
}
function withCap(cap: number, value: Cohort) {
  return { cap, top: value.top, peer: value.peer, bySigner: value.bySigner };
}

async function main() {
  const slots8 = Math.floor(CAP_8K / ML_DSA_44_SLOT),
    slots12 = Math.floor(CAP_12K / ML_DSA_44_SLOT);
  const total8 = emptySummary(),
    total12 = emptySummary();
  const earlier8 = cohort(),
    earlier12 = cohort(),
    later8 = cohort(),
    later12 = cohort();
  function visit(
    floor8: SplitSummary,
    floor12: SplitSummary,
    group8: Cohort,
    group12: Cohort,
  ) {
    return (group: Group, input: TxInput, row: TxRow) => {
      const instructions = decodeWireTransaction(
        input.raw,
        input.rpcVersion,
      ).instructions.map((instruction) => instruction.accountIndexes);
      // Calculate each capacity once per row, then aggregate that fixed result.
      const at8 = recordFloor(floor8, row.signers, instructions, slots8);
      const at12 = recordFloor(floor12, row.signers, instructions, slots12);
      recordCohort(group8, group, row.signers, at8, instructions.length);
      recordCohort(group12, group, row.signers, at12, instructions.length);
    };
  }
  await replayWindows(
    visit(total8, total12, earlier8, earlier12),
    visit(total8, total12, later8, later12),
  );
  assert.equal(total8.transactions, 571, "pinned overflow count");
  assert.equal(total8.impossible, 15, "8 KiB impossible count");
  assert.deepEqual(total8.batches, {
    "3": 363,
    "4": 2,
    "6": 98,
    "10": 1,
    "12": 92,
  });
  assert.equal(total12.transactions, 571, "pinned overflow count");
  assert.equal(total12.impossible, 0, "12 KiB impossible count");
  assert.deepEqual(total12.batches, {
    "1": 15,
    "2": 365,
    "3": 98,
    "5": 1,
    "6": 92,
  });
  console.log(
    JSON.stringify(
      {
        schemaVersion: 1,
        scope:
          "Arithmetic lower bound for contiguous top-level instruction groups in the pinned Token-2022 replay. Each candidate group retains only original referenced required signer positions plus fixed payer index 0, modeled as PQ signers. It preserves instruction order and counts signature slots only. It ignores message and account bytes, shared writable state, instruction semantics, fees, CPI, and atomicity. It makes no claim that any transaction can safely execute after a split.",
        signatureFloors: {
          eightKiB: { pqSigners: slots8, ...total8 },
          twelveKiB: { pqSigners: slots12, ...total12 },
        },
        earlier: {
          eightKiB: withCap(CAP_8K, earlier8),
          twelveKiB: withCap(CAP_12K, earlier12),
        },
        later: {
          eightKiB: withCap(CAP_8K, later8),
          twelveKiB: withCap(CAP_12K, later12),
        },
      },
      null,
      2,
    ),
  );
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
