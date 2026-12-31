import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import {
  CAP_8K,
  CAP_12K,
  ML_DSA_44_SLOT,
  PROGRAMS,
  type TxInput,
  type TxRow,
} from "./model.ts";
import { replayWindows } from "./token-recurrence.ts";
import { b58decode } from "./base58.ts";
import { decodeWireTransaction, eq, type Instruction } from "./wire.ts";

export function classify(
  rows: number[][],
  signers: number,
  staticCount: number,
  readonlyUnsigned: number,
  loadedWritable: number,
  slots: number,
) {
  const last = new Map<number, number>();
  const all = new Set([0]);
  for (const [i, row] of rows.entries()) {
    const required = new Set([0]);
    for (const key of row) {
      if (key < signers) {
        required.add(key);
        all.add(key);
      } else if (
        key < staticCount - readonlyUnsigned ||
        (key >= staticCount && key < staticCount + loadedWritable)
      ) {
        last.set(key, i);
      }
    }
    if (required.size > slots) return "instructionTooLarge";
  }
  if (all.size <= slots) return "singleGroup";

  // Cut at every boundary no writable non-signer spans. Combining these
  // minimal groups cannot reduce the signer count of any one of them.
  let end = 0;
  let group = new Set([0]);
  for (const [i, row] of rows.entries()) {
    for (const key of row) {
      if (key < signers) group.add(key);
      else end = Math.max(end, last.get(key) ?? i);
    }
    if (group.size > slots) return "forcedOverlap";
    if (i >= end) group = new Set([0]);
  }
  return "avoidable";
}

function counts() {
  return {
    instructionTooLarge: 0,
    singleGroup: 0,
    forcedOverlap: 0,
    avoidable: 0,
  };
}

const token = b58decode(PROGRAMS["Token-2022"][0]!);

// Reduce each instruction to its signer indices and any direct Burn or
// BurnChecked mint index. classify applies the original writability bounds.
export function burnRows(
  instructions: Instruction[],
  keys: Uint8Array[],
  signers: number,
) {
  return instructions.map(({ programIdIndex, accountIndexes, data }) => {
    const row = accountIndexes.filter((i) => i < signers);
    const mint = accountIndexes[1];
    if (
      accountIndexes.length >= 3 &&
      mint >= signers &&
      ((data[0] === 8 && data.length === 9) ||
        (data[0] === 15 && data.length === 10)) &&
      eq(keys[programIdIndex]!, token)
    )
      row.push(mint);
    return row;
  });
}

export function mintEvidence(
  rows: number[][],
  signers: number,
  forced: (rows: number[][]) => boolean,
) {
  if (!forced(rows)) return "other";
  const mints = new Set(rows.flat().filter((i) => i >= signers));
  for (const mint of mints) {
    if (forced(rows.map((row) => row.filter((i) => i < signers || i === mint))))
      return "oneMintSufficient";
  }
  return "multipleMintsNeeded";
}

function attribution() {
  return {
    oneMintSufficient: 0,
    multipleMintsNeeded: 0,
    other: 0,
    originallySuccessful: 0,
  };
}

function sample() {
  const result = { eightKiB: counts(), twelveKiB: counts() };
  const forcedCases = { eightKiB: attribution(), twelveKiB: attribution() };
  function visit(_group: string, input: TxInput, tx: TxRow) {
    const d = decodeWireTransaction(input.raw, input.rpcVersion);
    const rows = d.instructions.map((ix) => ix.accountIndexes);
    const keys = [
      ...d.staticKeys,
      ...input.meta.loadedWritable,
      ...input.meta.loadedReadonly,
    ];
    assert(
      d.instructions.every(
        (ix) =>
          ix.programIdIndex < keys.length &&
          ix.accountIndexes.every((index) => index >= 0 && index < keys.length),
      ),
      "invalid instruction account index",
    );
    const burns = burnRows(d.instructions, keys, d.numRequiredSignatures);
    for (const [cap, name] of [
      [CAP_8K, "eightKiB"],
      [CAP_12K, "twelveKiB"],
    ] as const) {
      const check = (instructions: number[][]) =>
        classify(
          instructions,
          d.numRequiredSignatures,
          d.staticKeys.length,
          d.numReadonlyUnsigned,
          input.meta.loadedWritable.length,
          Math.floor(cap / ML_DSA_44_SLOT),
        );
      const outcome = check(rows);
      result[name][outcome]++;
      if (outcome !== "forcedOverlap") continue;
      const evidence = mintEvidence(
        burns,
        d.numRequiredSignatures,
        (subset) => check(subset) === "forcedOverlap",
      );
      forcedCases[name][evidence]++;
      forcedCases[name].originallySuccessful += Number(tx.succeeded);
    }
  }
  return { result, forcedCases, visit };
}

async function main() {
  const earlier = sample(),
    later = sample();
  await replayWindows(earlier.visit, later.visit);
  for (const [window, expected] of [
    [earlier, 206],
    [later, 365],
  ] as const) {
    for (const name of ["eightKiB", "twelveKiB"] as const) {
      const tally = window.result[name];
      const {
        oneMintSufficient,
        multipleMintsNeeded,
        other,
        originallySuccessful,
      } = window.forcedCases[name];
      assert.equal(
        oneMintSufficient + multipleMintsNeeded + other,
        tally.forcedOverlap,
      );
      assert(originallySuccessful <= tally.forcedOverlap);
      assert.equal(
        Object.values(tally).reduce((a, b) => a + b, 0),
        expected,
      );
    }
  }
  console.log(
    JSON.stringify(
      {
        schemaVersion: 1,
        scope:
          "Selected Token-2022 transactions modeled above 12 KiB. Each contiguous group retains the payer and referenced signers as ML-DSA-44. Forced overlap means every signature-feasible partition repeats a declared writable non-signer account index across groups. For forced cases we separately test whether repeated mint positions in direct Token-2022 Burn or BurnChecked layouts suffice to force overlap. Originally successful refers to the observed transaction. No inference about actual writes, independence, execution or full message fit.",
        forcedCases: { earlier: earlier.forcedCases, later: later.forcedCases },
        earlier: earlier.result,
        later: later.result,
      },
      null,
      2,
    ),
  );
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
