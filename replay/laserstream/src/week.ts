import { checkModel } from "./week-provenance.ts";
import { DatabaseSync } from "node:sqlite";
import { authorize, rpcBatchSize } from "./budget.ts";
import { getBlock, getFinalizedSlot, redact, rpcCall } from "./rpc.ts";
import {
  readFileSync,
  writeFileSync,
  mkdirSync,
  renameSync,
  existsSync,
} from "node:fs";
import { analyze, targets, buckets } from "./week-model.ts";

const day = 86400;
async function timestamp(slot: number) {
  for (let i = 0; i < 32; i++) {
    try {
      const time = await rpcCall<number | null>("getBlockTime", [slot + i]);
      if (time && Number.isSafeInteger(time)) return { slot: slot + i, time };
    } catch (e) {
      if (![-32007, -32009].includes((e as { code: number }).code)) throw e;
    }
  }
  throw Error("Time unavailable at " + slot);
}
async function boundary(end: { slot: number; time: number }, target: number) {
  let lo = await timestamp(end.slot - 6 * (end.time - target + 100)),
    hi = end;
  if (lo.time >= target || hi.time < target)
    throw Error("Date outside bracket");
  for (let i = 0; i < 32 && hi.slot - lo.slot > 1; i++) {
    const next = await timestamp(Math.floor((lo.slot + hi.slot) / 2));
    if (next.slot >= hi.slot) {
      const first = await timestamp(lo.slot + 1);
      if (first.slot === hi.slot) break;
      if (first.time >= target) hi = first;
      else lo = first;
    } else if (next.time >= target) hi = next;
    else lo = next;
  }
  if (Math.abs(hi.time - target) > 30)
    throw Error("Boundary too far from UTC midnight");
  return hi.slot;
}
async function main() {
  const date = process.argv[2];
  const start = Date.parse(date + "T00:00:00Z") / 1000;
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
    !Number.isSafeInteger(start) ||
    start < 1 ||
    new Date(start * 1000).toISOString().slice(0, 10) !== date
  )
    throw Error("Supply a UTC start date YYYY-MM-DD");
  if (
    process.argv.length > 4 ||
    (process.argv[3] && process.argv[3] !== "--check-budget")
  )
    throw Error("Unexpected sampler argument");
  const dir = "out/week-" + date;
  mkdirSync(dir, { recursive: true });
  const manifest = dir + "/plan.json";
  function planned(bounds: number[]) {
    if (bounds.length !== 8) throw Error("Invalid plan");
    return bounds
      .slice(0, -1)
      .flatMap((b, i) => targets(b, bounds[i + 1]))
      .filter((slot) => !existsSync(dir + "/" + slot + ".json"));
  }
  if (existsSync(manifest)) checkModel(dir);
  const pending = existsSync(manifest)
    ? planned(JSON.parse(readFileSync(manifest, "utf8")))
    : null;
  if (pending?.length === 0 && !process.argv[3]) {
    console.log("All slots cached");
    return;
  }
  const db = new DatabaseSync("out/mainnet.sqlite");
  try {
    await authorize(
      db,
      rpcBatchSize(pending?.length || 7 * buckets),
      true,
      "week",
    );
    if (process.argv[3] === "--check-budget") return;
    if (!existsSync(manifest)) {
      checkModel(dir, true);
      let point = await timestamp((await getFinalizedSlot()) - 50);
      if (point.time < start + 7 * day)
        throw Error("Choose seven complete days");
      const bounds: number[] = [];
      for (let i = 7; i >= 0; i--) {
        const slot = await boundary(point, start + i * day);
        bounds.unshift(slot);
        point = await timestamp(slot);
        console.log(
          "Boundary",
          new Date(point.time * 1000).toISOString(),
          slot,
        );
      }
      writeFileSync(manifest, JSON.stringify(bounds));
    }
    const remaining =
      pending ?? planned(JSON.parse(readFileSync(manifest, "utf8")));
    let done = 0,
      failed = 0;
    async function worker(tasks: number[]) {
      while (tasks.length) {
        const slot = tasks.shift()!;
        const file = dir + "/" + slot + ".json";
        if (existsSync(file)) continue;
        try {
          const block = await getBlock(slot);
          const result = block ? analyze(block) : { slot, unavailable: true };
          writeFileSync(file + ".tmp", JSON.stringify(result));
          renameSync(file + ".tmp", file);
          if (++done % 100 === 0) console.log("Completed", done, slot);
        } catch (e) {
          console.error(slot, redact(String(e)).slice(0, 160));
          if (++failed >= 8) {
            tasks.length = 0;
            break;
          }
        }
      }
    }
    while (remaining.length && failed < 8) {
      const tasks = remaining.splice(0, rpcBatchSize(remaining.length));
      await authorize(db, tasks.length, false, "week");
      await Promise.all(Array.from({ length: 10 }, () => worker(tasks)));
    }
    console.log({ done, failed });
    if (failed) throw Error("Retry to complete missing blocks");
  } finally {
    db.close();
  }
}
main().catch((e) => {
  console.error(redact(String(e)));
  process.exitCode = 1;
});
