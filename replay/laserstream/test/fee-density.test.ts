import { test } from "node:test";
import assert from "node:assert/strict";
import { aggregateFeeDensity, type FeeDensityRow } from "../src/fee-density.ts";
import { packSlot, type PackingRow } from "../src/packing.ts";

function row(overrides: Partial<FeeDensityRow> = {}): FeeDensityRow {
  return {
    bucket: 0,
    originalBytes: 300,
    pqBytes: 4_000,
    cu: 100,
    fee: 10_000,
    signatures: 1,
    ...overrides,
  };
}

test("100% adoption is identical to packSlot for both caps", () => {
  const fees = [
    row({ pqBytes: 8_192, cu: 99_999_950 }),
    row({ pqBytes: 8_193, cu: 51 }),
    row({ pqBytes: 12_288, cu: 50 }),
    row({ pqBytes: 12_289, cu: 1 }),
  ];
  const packingRows: PackingRow[] = fees.map((fee, i) => ({
    originalBytes: fee.originalBytes,
    pqBytes: fee.pqBytes,
    cu: fee.cu,
    signature: `row-${i}`,
  }));
  const report = aggregateFeeDensity([{ slot: 1, fees }]);
  const scenarios = report.scenarios.filter(
    (scenario) => scenario.adoption === 100,
  );
  const expected = packSlot(packingRows)[3];
  const byCap = new Map(
    scenarios.map((scenario) => [scenario.cap, scenario.modeled]),
  );
  assert.deepEqual(
    [byCap.get(8_192)?.packed, byCap.get(12_288)?.packed],
    [expected.packed8, expected.packed12],
  );
  assert.deepEqual(
    [byCap.get(8_192)?.packedBytes, byCap.get(12_288)?.packedBytes],
    [expected.packedBytes8, expected.packedBytes12],
  );
  assert.deepEqual(
    [byCap.get(8_192)?.packedCu, byCap.get(12_288)?.packedCu],
    [expected.packedCu8, expected.packedCu12],
  );
  assert.deepEqual(
    [byCap.get(8_192)?.excluded, byCap.get(12_288)?.excluded],
    [
      {
        overCap: expected.over8192,
        cuLimited: expected.cuLimited8,
        byteLimited: expected.byteLimited8,
      },
      {
        overCap: expected.over12288,
        cuLimited: expected.cuLimited12,
        byteLimited: expected.byteLimited12,
      },
    ],
  );
});

test("uses precomputed nested cohorts, resets packing per block, and retains paired baselines", () => {
  const report = aggregateFeeDensity([
    { slot: 1, fees: [row({ bucket: 9 }), row({ bucket: 10 })] },
    { slot: 2, fees: [row({ bucket: 24 }), row({ bucket: 25 })] },
  ]);
  assert.equal(report.rows, 4);
  assert.deepEqual(
    report.scenarios
      .filter((s) => s.cap === 8_192)
      .map((s) => s.modeled.packed),
    [4, 4, 4, 4],
  );
  assert.deepEqual(
    report.scenarios
      .filter((s) => s.cap === 8_192)
      .map((s) => s.modeled.packedBytes),
    [5_124, 12_524, 16_224, 16_224],
  );
  assert.deepEqual(
    report.baseline.map((s) => s.packedBytes),
    [1_424, 1_424],
  );
  assert.equal(report.scenarios[0].packedDelta, 0);
});

test("leader proxy keeps priority fees, clamps under-base fees, and reports them", () => {
  const report = aggregateFeeDensity([
    {
      slot: 3,
      fees: [
        row({ fee: 9_000, signatures: 2 }),
        row({ fee: 2_499, signatures: 1 }),
      ],
    },
  ]);
  const scenario = report.scenarios.find(
    (s) => s.adoption === 100 && s.cap === 8_192,
  )!;
  assert.equal(scenario.modeled.leaderLamports, 4_000);
  assert.equal(scenario.modeled.feeTooLow, 2);
  assert.equal(report.observedFeeTooLow, 2);
  assert.equal(scenario.leaderLamportsDelta, 0);
});

test("leader fees reconcile between packed and exclusive loss reasons", () => {
  const report = aggregateFeeDensity([
    {
      slot: 4,
      fees: [
        row({ pqBytes: 12_289, fee: 10_000 }),
        row({ pqBytes: 8_000, cu: 100_000_001, fee: 20_000 }),
        ...Array.from({ length: 651 }, () =>
          row({ pqBytes: 8_000, cu: 0, fee: 40_000 }),
        ),
      ],
    },
  ]);
  const totals = report.scenarios.find(
    (s) => s.adoption === 100 && s.cap === 8_192,
  )!.modeled;
  assert.deepEqual(totals.excluded, {
    overCap: 1,
    cuLimited: 1,
    byteLimited: 1,
  });
  assert.deepEqual(totals.excludedLamports, {
    overCap: 7_500,
    cuLimited: 17_500,
    byteLimited: 37_500,
  });
  assert.equal(
    totals.leaderLamports +
      Object.values(totals.excludedLamports).reduce((a, b) => a + b, 0),
    7_500 + 17_500 + 651 * 37_500,
  );
});

test("rejects malformed or duplicate observations explicitly", () => {
  assert.throws(
    () => aggregateFeeDensity([{ slot: 1, fees: [row({ bucket: 100 })] }]),
    /Invalid fee-density row/,
  );
  assert.throws(
    () =>
      aggregateFeeDensity([
        { slot: 1, fees: [] },
        { slot: 1, fees: [] },
      ]),
    /duplicate/,
  );
});
