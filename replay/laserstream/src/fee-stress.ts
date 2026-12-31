import { DatabaseSync } from "node:sqlite";
import { createHash } from "node:crypto";
import {
  readFileSync,
  writeFileSync,
  mkdirSync,
  existsSync,
  renameSync,
} from "node:fs";
import { authorize } from "./budget.ts";
import { collect, type Evidence } from "./forensic-input.ts";
import { aggregateFeeDensity } from "./fee-density.ts";
import type { SlotResult } from "./slot.ts";

const firstSlot = 486320433,
  lastSlot = 486357457;
const dir = "out/fee-stress-v1/";
const hash = (v: unknown) =>
  createHash("sha256").update(JSON.stringify(v)).digest("hex");
function select(db: DatabaseSync) {
  const selected = [],
    sample: number[] = [];
  for (const row of db
    .prepare(
      "SELECT result FROM slots WHERE slot BETWEEN ? AND ? ORDER BY slot",
    )
    .iterate(firstSlot, lastSlot)) {
    const r: SlotResult = JSON.parse(String(row.result));
    if (
      r.missingCu ||
      r.nonVotes !== r.measured ||
      r.scenarios.map((s) => s.adoption).join(",") !== "10,25,50,100"
    )
      throw Error("Incomplete journal");
    sample.push(r.slot);
    if (
      !r.scenarios.some(
        (s) =>
          s.byteLimited8 || s.byteLimited12 || s.cuLimited8 || s.cuLimited12,
      )
    )
      continue;
    const { slot, measured, over8192, over12288, observedCu } = r;
    selected.push({
      slot,
      measured,
      over8192,
      over12288,
      observedCu,
      weekly: false,
      fees: true,
    });
  }
  if (
    sample.length !== 37000 ||
    sample[0] !== firstSlot ||
    sample.at(-1) !== lastSlot
  )
    throw Error("Expected frozen stream interval");
  return {
    firstSlot,
    lastSlot,
    blocks: sample.length,
    slotListSha256: hash(sample),
    selected,
  };
}
if (process.argv[2] === "--select") {
  const db = new DatabaseSync("out/mainnet.sqlite", { readOnly: true });
  try {
    const selection = select(db);
    writeFileSync("out/fee-targets.json", JSON.stringify(selection) + "\n");
    console.log(selection.selected.length, hash(selection));
  } finally {
    db.close();
  }
} else if (["--fetch", "--export"].includes(process.argv[2])) {
  const manifest: ReturnType<typeof select> = JSON.parse(
    readFileSync(
      new URL("../fixtures/fee-targets.json", import.meta.url),
      "utf8",
    ),
  );
  if (
    hash(manifest) !==
    "cdf3c532d7274aff8dc9808bfbce7ab4abcb875563795e336dd80887ee49ee6c"
  )
    throw Error("Changed target manifest");
  const targets = manifest.selected;
  if (process.argv[2] === "--fetch") {
    mkdirSync(dir, { recursive: true });
    const pending = targets.filter((t) => !existsSync(dir + t.slot + ".json"));
    if (pending.length) {
      const db = new DatabaseSync("out/mainnet.sqlite");
      try {
        await authorize(db, pending.length, false, "week");
      } finally {
        db.close();
      }
    }
    for (const t of pending) {
      const file = dir + t.slot + ".json";
      const b = await collect(t);
      writeFileSync(file + ".tmp", JSON.stringify(b));
      renameSync(file + ".tmp", file);
    }
  } else {
    const blocks = targets.map((t) => {
      const block: Evidence = JSON.parse(
        readFileSync(dir + t.slot + ".json", "utf8"),
      );
      const fees = block.fees;
      if (
        block.slot !== t.slot ||
        fees.length !== t.measured ||
        fees.filter((f) => f.pqBytes > 8192).length !== t.over8192 ||
        fees.filter((f) => f.pqBytes > 12288).length !== t.over12288 ||
        fees.reduce((n, f) => n + f.cu, 0) !== t.observedCu
      )
        throw Error("Input mismatch");
      return block;
    });
    const report = aggregateFeeDensity(blocks);
    const perSlot = blocks.map((b) => {
      const r = aggregateFeeDensity([b]);
      if (
        r.observedFeeTooLow ||
        r.baseline.some((s) => s.packed !== r.rows) ||
        !r.scenarios.some(
          (s) => s.modeled.excluded.byteLimited || s.modeled.excluded.cuLimited,
        )
      )
        throw Error("Unreconciled slot " + b.slot);
      return {
        slot: b.slot,
        baseline: r.baseline[0],
        cases: r.scenarios.map((s) => s.modeled),
      };
    });
    const scenarios = report.scenarios.map((s, i) => ({
      ...s,
      byteLimitedBlocks: perSlot.filter(
        (b) => b.cases[i].excluded.byteLimited > 0,
      ).length,
      cuLimitedBlocks: perSlot.filter((b) => b.cases[i].excluded.cuLimited > 0)
        .length,
    }));
    writeFileSync(
      "out/fee-stress.json",
      JSON.stringify({
        schemaVersion: 1,
        source: "Helius JSON-RPC",
        cluster: "mainnet-beta",
        commitment: "finalized",
        firstSlot,
        lastSlot,
        observedBlocks: manifest.blocks,
        slotListSha256: manifest.slotListSha256,
        selection:
          "Union of blocks constrained by entry bytes or execution CU in any modeled case. Conditional fee estimates only, excluding tips and votes. Cases follow scenario order.",
        manifestSha256: hash(manifest),
        ...report,
        scenarios,
        perSlot,
      }) + "\n",
    );
  }
} else throw Error("Use --select, --fetch or --export");
