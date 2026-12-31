import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { publicBlock } from "./token-peaks.ts";
import {
  collectWindow,
  summarize,
  verifySelection,
  type Tagged,
  type Pin,
} from "./token-volume.ts";

type Pair = { top: Pin; peer: Pin };

export function describe(rows: Tagged[], max: number) {
  function concentration(signers: number) {
    const selected = rows.filter((r) => r.signers === signers && r.over);
    const slots = [...new Set(selected.map((r) => r.slot))]
      .map((slot) => ({
        slot,
        count: selected.filter((r) => r.slot === slot).length,
      }))
      .sort((a, b) => b.count - a.count || a.slot - b.slot);
    const byTag = [...new Set(selected.map((r) => r.tag))]
      .sort((a, b) => a - b)
      .map((tag) => {
        const same = selected.filter((r) => r.tag === tag);
        return {
          tag,
          count: same.length,
          successful: same.filter((r) => r.succeeded).length,
        };
      });
    return {
      count: selected.length,
      blocks: slots.length,
      largestTwo: slots.slice(0, 2).reduce((n, s) => n + s.count, 0),
      slots,
      firstDirectTag: byTag,
    };
  }
  return {
    ...summarize(rows, max),
    four: concentration(4),
    seven: concentration(7),
  };
}

export function verifyFollowup(pairs: Pair[]) {
  assert.equal(
    createHash("sha256").update(JSON.stringify(pairs)).digest("hex"),
    "e54f89d87ca6c16e94cc876e6bcf5180c87cc43bd17cc924d75ca3a7a208623f",
    "unexpected follow-up block identities",
  );
}

export async function replayWindows(
  earlierVisitor?: Parameters<typeof collectWindow>[4],
  laterVisitor?: Parameters<typeof collectWindow>[4],
) {
  const args = process.argv.slice(2);
  assert(
    args.length === 1 && args[0],
    "Choose --fetch or the directory containing all forty blocks",
  );
  const input = args[0];
  const { pairs: prior } = JSON.parse(
    readFileSync(new URL("../token-volume.json", import.meta.url), "utf8"),
  );
  const { pairs } = JSON.parse(
    readFileSync(new URL("../token-recurrence.json", import.meta.url), "utf8"),
  );
  verifySelection(prior);
  verifyFollowup(pairs);
  let requests = 0;
  const load: typeof publicBlock = async (slot) => {
    if (input !== "--fetch")
      return JSON.parse(readFileSync(input + "/" + slot + ".json", "utf8"));
    if (requests++) await sleep(3500);
    return publicBlock(slot);
  };
  const earlier = await collectWindow(
    prior,
    load,
    486440000,
    486454999,
    earlierVisitor,
  );
  const later = await collectWindow(
    pairs,
    load,
    486455000,
    486457999,
    laterVisitor,
  );
  return { prior, pairs, earlier, later };
}

async function main() {
  const { prior, pairs, earlier, later } = await replayWindows();
  const max = Math.max(
    7,
    ...[earlier, later].flatMap((g) =>
      [...g.top, ...g.peer].map((r) => r.signers),
    ),
  );
  const window = (g: typeof earlier) => ({
    top: describe(g.top, max),
    peer: describe(g.peer, max),
  });
  console.log(
    JSON.stringify(
      {
        schemaVersion: 1,
        source:
          "Helius LaserStream volume selection and finalized Solana public RPC replay",
        scope:
          "Each window includes ten blocks ranked by direct Token-2022 transaction count and ten distinct workload peers. Counts above 12,288 bytes assume every signer uses ML-DSA-44. Original success predates modeling. Four and seven count overflows only. Tag is the first direct instruction byte, or -1 for empty data.",
        priorPairs: prior,
        pairs,
        earlier: {
          firstSlot: 486440000,
          lastSlot: 486454999,
          ...window(earlier),
        },
        later: { firstSlot: 486455000, lastSlot: 486457999, ...window(later) },
      },
      null,
      2,
    ),
  );
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
