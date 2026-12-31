/** Replay the fixed Token-2022 volume pairs. No raw transactions leave the process. */
import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { CAP_12K, measureTx, type TxRow } from "./model.ts";
import { transactionInput } from "./rpc.ts";
import { firstTokenTag, publicBlock } from "./token-peaks.ts";

export type Pin = {
  slot: number;
  blockhash: string;
  measured: number;
  over12288: number;
};
type Group = "top" | "peer";
type Observation = { signers: number; succeeded: boolean; over: boolean };

export function observe(
  row:
    | (Pick<TxRow, "signers" | "programs" | "succeeded"> & {
        sizes: { all: number | null };
      })
    | null,
): Observation[] {
  if (!row?.programs.includes("Token-2022") || row.sizes.all === null)
    return [];
  return [
    {
      signers: row.signers,
      succeeded: row.succeeded,
      over: row.sizes.all > CAP_12K,
    },
  ];
}

export function summarize(rows: Observation[], maxSigners: number) {
  function counts(group: Observation[]) {
    return {
      measured: group.length,
      over12288: group.filter((r) => r.over).length,
      successful: group.filter((r) => r.succeeded).length,
      successfulOver12288: group.filter((r) => r.succeeded && r.over).length,
    };
  }
  return {
    ...counts(rows),
    bySigner: Array.from({ length: maxSigners }, (_, i) => ({
      signers: i + 1,
      ...counts(rows.filter((r) => r.signers === i + 1)),
    })),
  };
}

export type Tagged = Observation & { slot: number; tag: number };

export async function collectWindow(
  pairs: Record<Group, Pin>[],
  load: typeof publicBlock,
  first: number,
  last: number,
  onOverflow?: (
    group: Group,
    input: ReturnType<typeof transactionInput>,
    measured: TxRow,
  ) => void,
) {
  assert.equal(pairs.length, 10);
  const seen = new Set<number>();
  const groups: Record<Group, Tagged[]> = { top: [], peer: [] };
  for (const pair of pairs) {
    for (const group of ["top", "peer"] as const) {
      const pin = pair[group];
      assert(
        Number.isSafeInteger(pin.slot) &&
          pin.slot >= first &&
          pin.slot <= last &&
          !seen.has(pin.slot),
        "invalid volume slot",
      );
      assert(
        typeof pin.blockhash === "string" &&
          pin.blockhash.length > 0 &&
          Number.isSafeInteger(pin.measured) &&
          pin.measured > 0 &&
          Number.isSafeInteger(pin.over12288) &&
          pin.over12288 >= 0 &&
          pin.over12288 <= pin.measured,
        "invalid volume measurements",
      );
      seen.add(pin.slot);
      const block = await load(pin.slot);
      assert.equal(block.blockhash, pin.blockhash, "finalized block mismatch");
      const rows = block.transactions.flatMap((raw, i) => {
        const tx = transactionInput(raw, pin.slot);
        const measured = measureTx(i, tx, "instructions");
        return observe(measured).map((row) => {
          if (row.over && measured) onOverflow?.(group, tx, measured);
          const tag = firstTokenTag(tx);
          assert(
            tag !== undefined,
            "direct transaction missing Token-2022 instruction",
          );
          return { ...row, slot: pin.slot, tag };
        });
      });
      assert.equal(rows.length, pin.measured, "direct measurement mismatch");
      assert.equal(
        rows.filter((r) => r.over).length,
        pin.over12288,
        "modeled count mismatch",
      );
      groups[group].push(...rows);
    }
  }
  return groups;
}

export async function replay(
  pairs: Record<Group, Pin>[],
  load: typeof publicBlock,
) {
  const groups = await collectWindow(pairs, load, 486440000, 486454999);
  const max = Math.max(
    ...groups.top.map((r) => r.signers),
    ...groups.peer.map((r) => r.signers),
  );
  const top = summarize(groups.top, max);
  const peer = summarize(groups.peer, max);
  return { top, peer };
}

export function verifySelection(pairs: unknown) {
  assert.equal(
    createHash("sha256").update(JSON.stringify(pairs)).digest("hex"),
    "4fa1f16335e45322abf75e0cad4ca0761fc6bc38e878e9e952762e9b8895fa2d",
    "unexpected volume selection or block identities",
  );
}

async function main() {
  const args = process.argv.slice(2);
  assert(args.length === 1 && args[0], "Choose --fetch or a local directory");
  const input = args[0];
  const { pairs } = JSON.parse(
    readFileSync(new URL("../token-volume.json", import.meta.url), "utf8"),
  );
  verifySelection(pairs);
  let requests = 0;
  const result = await replay(pairs, async (slot) => {
    if (input !== "--fetch")
      return JSON.parse(readFileSync(input + "/" + slot + ".json", "utf8"));
    if (requests++) await sleep(3500);
    return publicBlock(slot);
  });
  console.log(JSON.stringify({ pairs, ...result }, null, 2));
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
