import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  cases,
  priorityFees,
  projection,
  verifySource,
} from "./fee-rounding.mjs";

test("the pinned floor and documented ceiling differ only at fractional lamports", () => {
  assert.deepEqual(
    cases.map(([units, microLamports]) => priorityFees(units, microLamports)),
    [
      {
        units: 200000,
        microLamports: 0,
        pinnedPriorityLamports: 0,
        documentedPriorityLamports: 0,
        differs: false,
      },
      {
        units: 200000,
        microLamports: 1,
        pinnedPriorityLamports: 0,
        documentedPriorityLamports: 1,
        differs: true,
      },
      {
        units: 200000,
        microLamports: 5,
        pinnedPriorityLamports: 1,
        documentedPriorityLamports: 1,
        differs: false,
      },
      {
        units: 200001,
        microLamports: 5,
        pinnedPriorityLamports: 1,
        documentedPriorityLamports: 2,
        differs: true,
      },
    ],
  );
});

test("the source projection rejects changed pinned arithmetic", () => {
  const source =
    "value.dividedToIntegerBy(\nMICRO_LAMPORTS_PER_LAMPORTS.toString())";
  verifySource(source);
  assert.throws(() =>
    verifySource(source.replace("dividedToIntegerBy", "dividedBy")),
  );
});

test("the saved live read preserves both message formats and the documented fees", () => {
  const saved = JSON.parse(
    readFileSync(new URL("../../data/fee-rounding.json", import.meta.url)),
  );
  const { live, ...offline } = saved;
  assert.deepEqual(offline, projection());
  assert(Number.isFinite(Date.parse(live.checkedAt)));
  assert.deepEqual(
    saved.live.formats.map((row) => row.format),
    ["legacy", "v0"],
  );
  for (const { observations } of saved.live.formats) {
    assert.deepEqual(
      observations.map((r) => [r.units, r.microLamports]),
      cases,
    );
    assert(
      observations.every((r) => Number.isSafeInteger(r.slot) && r.slot > 0),
    );
    const base = observations[0].feeLamports;
    for (const [i, row] of observations.entries()) {
      const expected = saved.cases[i];
      assert.equal(row.feeLamports - base, expected.documentedPriorityLamports);
      assert.equal(
        row.feeLamports - base - expected.pinnedPriorityLamports,
        expected.differs ? 1 : 0,
      );
    }
    assert.deepEqual(
      observations.map((row) => row.feeLamports),
      [5000, 5001, 5001, 5002],
    );
  }
});
