import { test } from "node:test";
import assert from "node:assert/strict";
import { offlineSamples } from "../src/offline.ts";
import {
  analyze,
  buckets,
  targets,
  type StudyBlock,
} from "../src/week-model.ts";
import { aggregate, comparePacking, study } from "../src/week-summary.ts";
import { summarizeSlot } from "../src/slot.ts";
import { packSlot, type PackingRow } from "../src/packing.ts";

test("deterministic midpoints cover a whole day without reusing a target", () => {
  const slots = targets(8000, 8000 + buckets * 250);
  assert.equal(slots.length, 1440);
  assert.equal(slots[0], 8125);
  assert.equal(slots.at(-1), 8000 + buckets * 250 - 125);
  assert.equal(new Set(slots).size, 1440);
  assert.throws(() => targets(2, 3));
});
const examples = offlineSamples().map((b) => ({
  ...b,
  source: "rpc" as const,
  blockTime: 1700000000,
  txs: b.txs.map((t) => ({
    ...t,
    meta: { ...t.meta, computeUnitsConsumed: 100 },
  })),
}));
test("saved fixtures agree with the consecutive slot model and split without double counting", () => {
  const rows = examples.map(analyze);
  const total = aggregate(rows);
  assert.equal(total.nonVotes, 20);
  for (const [i, b] of examples.entries()) {
    const reference = summarizeSlot(b);
    assert.equal(rows[i].curve[0], reference.over8192);
    assert.equal(rows[i].curve[8], reference.over12288);
    assert.deepEqual(rows[i].packing, reference.scenarios);
  }
  assert.deepEqual(total.groups.all, total.groups["model:all"]);
  for (const key of ["measured", "over8192", "over12288"] as const) {
    for (const names of [
      ["lookup", "static"],
      ["failed", "success"],
      ["signers:1", "signers:2", "signers:3", "signers:4+"],
    ]) {
      assert.equal(
        names.reduce((n, name) => n + (total.groups[name]?.[key] ?? 0), 0),
        total.groups.all[key],
      );
    }
  }
  assert.equal(total.cu, 2000);
  assert.equal(total.packing[3].adopted, 20);
  assert.throws(() => aggregate([{ ...rows[0], curve: [] }]));
});
test("weekly export preserves missing targets and uses block-weighted CU rank with slot tie breaks", () => {
  const base = analyze(examples[0]);
  const bounds = Array.from({ length: 8 }, (_, i) => 1 + buckets * i);
  const first = Date.parse("2026-01-01T00:00:00Z") / 1000;
  const read = (slot: number) => ({
    ...base,
    slot,
    time: first + (slot - 1) * 60,
    cu: slot > 9000 ? 200 : 100,
  });
  const result = study("2026-01-01", bounds, (s) =>
    s === 1 ? { slot: s, unavailable: true } : read(s),
  ).result;
  assert.equal(result.blocks, 10079);
  assert.deepEqual(result.unavailable, [1]);
  assert.equal(result.days[0].blocks, 1439);
  assert.equal(result.highLoad.blocks, 1008);
  assert.equal(result.highLoad.minCu, 200);
  assert.equal(result.endExclusive, "2026-01-08");
  assert.throws(() => study("2026-01-01", bounds, () => base), /identity/);
  assert.throws(
    () => study("2026-01-01", bounds, (slot) => ({ slot, unavailable: true })),
    /Insufficient/,
  );
  assert.throws(
    () =>
      study("2026-01-01", bounds, (slot) => ({
        ...read(slot),
        time: first - 1,
      })),
    /date/,
  );
});

import { spawnSync } from "node:child_process";
import { slotHeader } from "../src/slot-csv.ts";
test("offline comparison adapter accepts finalized blocks and rejects duplicates and wrong clusters", () => {
  const record = {
    slot: 12,
    cluster: "mainnet-beta",
    commitment: "finalized",
    result: { blockTime: 1700000000, transactions: [] },
  };
  const run = (...records: unknown[]) =>
    spawnSync(process.execPath, ["--import", "tsx", "src/compare-input.ts"], {
      input: records.map((row) => JSON.stringify(row)).join("\n"),
      encoding: "utf8",
    });
  const good = run(record);
  assert.equal(good.status, 0);
  assert.equal(good.stdout, slotHeader + "\n12,1700000000,0,0,0,0,0,0\n");
  assert.equal(run(record, record).status, 1);
  assert.equal(run({ ...record, cluster: "devnet" }).status, 1);
});

test("paired packing can reverse the wire gain into fewer packed transactions", () => {
  const rows: PackingRow[] = [
    { signature: "large", originalBytes: 300, pqBytes: 12288, cu: 1 },
    ...Array.from({ length: 743 }, (_, i) => ({
      signature: `small-${i}`,
      originalBytes: 300,
      pqBytes: 7000,
      cu: 1,
    })),
  ];
  const block = {
    slot: 42,
    nonVotes: rows.length,
    unencodable: 0,
    missingCu: 0,
    packing: packSlot(rows),
  } as StudyBlock;

  const outcome = comparePacking([block])[3];
  assert.equal(outcome.more, 0);
  assert.equal(outcome.equal, 0);
  assert.equal(outcome.fewer, 1);
  assert.deepEqual(outcome.constrained, [
    {
      slot: 42,
      wireGain: 1,
      packed8: 743,
      packed12: 742,
      byteLimited8: 0,
      byteLimited12: 2,
      cuLimited8: 0,
      cuLimited12: 0,
    },
  ]);
});

test("paired packing rejects mismatched scenario totals", () => {
  const rows: PackingRow[] = [
    { signature: "tx", originalBytes: 300, pqBytes: 4000, cu: 1 },
  ];
  const packing = packSlot(rows);
  const invalid = {
    slot: 43,
    nonVotes: rows.length,
    unencodable: 0,
    missingCu: 0,
    packing: packing.map((scenario, i) =>
      i === 0 ? { ...scenario, packed8: scenario.packed8 + 1 } : scenario,
    ),
  } as StudyBlock;

  assert.throws(
    () => comparePacking([invalid]),
    /Packing totals disagree at 43/,
  );
});
