import { test } from "node:test";
import assert from "node:assert/strict";
import { packSlot, type PackingRow } from "../src/packing.ts";

function row(
  pqBytes: number | null,
  cu: number | null = 100,
  signature = "tx",
): PackingRow {
  return { signature, originalBytes: 300, pqBytes, cu };
}

test("all four targets use repeatable, nested signature cohorts", () => {
  const rows = Array.from({ length: 1000 }, (_, i) =>
    row(4000, 100, String(i)),
  );
  const runs = packSlot(rows);
  assert.deepEqual(
    runs.map((r) => r.adoption),
    [10, 25, 50, 100],
  );
  assert.deepEqual(packSlot([...rows].reverse()), runs);
  for (const r of runs) {
    assert.ok(Math.abs(r.adopted - r.adoption * 10) < 60);
    assert.equal(r.modeledBytes, r.originalBytes + r.adopted * (4000 - 300));
  }
  for (const sample of rows.slice(0, 100)) {
    const counts = packSlot([sample]).map((r) => r.adopted);
    assert.equal(counts[3], 1);
    assert.deepEqual(counts, [...counts].sort());
  }
});

test("enforces wire caps before adding entry overhead and pools shreds per slot", () => {
  const r = packSlot([row(8192), row(8193), row(12288), row(12289)])[3];
  assert.equal(r.over8192, 3);
  assert.equal(r.over12288, 1);
  assert.equal(r.packed8, 1);
  assert.equal(r.packed12, 3);
  assert.equal(r.packedBytes8, 8192 + 56);
  assert.equal(r.packedBytes12, 8192 + 8193 + 12288 + 3 * 56);
  assert.equal(r.originalShreds, 2);
  assert.equal(
    r.modeledShreds,
    Math.ceil((8192 + 8193 + 12288 + 12289 + 4 * 56) / 963),
  );
});

test("missing CU stays unknown and unencodable rows leave both byte totals", () => {
  const r = packSlot([row(5000, null), row(null, 432), row(4020, 0)])[3];
  assert.equal(r.adopted, 3);
  assert.equal(r.unencodable, 1);
  assert.equal(r.observedCu, 432);
  assert.equal(r.missingCu, 1);
  assert.equal(r.packed8, 1);
  assert.equal(r.packedCu8, 0);
  assert.equal(r.originalBytes, 2 * (300 + 56));
  assert.equal(r.modeledBytes, 5000 + 4020 + 112);
});

test("after a CU rejection the next smaller transaction can still fit", () => {
  const r = packSlot([row(9000, 99_999_950), row(4100, 51), row(4100, 50)])[3];
  assert.equal(r.packedCu12, 100_000_000);
  assert.equal(r.cuLimited12, 1);
  assert.equal(r.packed12, 2);
  assert.equal(r.cuLimited8, 0);
  assert.equal(r.packedCu8, 101);
});

test("each cap independently admits up to 5 MiB including entry overhead", () => {
  const rows = Array.from({ length: 641 }, (_, i) => row(8136, 1, String(i)));
  const r = packSlot(rows)[3];
  assert.equal(r.packedBytes12, 5 * 2 ** 20);
  assert.equal(r.packed8, 640);
  assert.equal(r.byteLimited8, 1);
  assert.equal(r.byteLimited12, 1);
  assert.equal(r.cuLimited12, 0);
});

test("empty slots contribute zero shreds and invalid telemetry fails explicitly", () => {
  for (const { adoption, ...fields } of packSlot([])) {
    assert.ok(adoption > 0);
    assert.ok(Object.values(fields).every((value) => value === 0));
  }
  for (const invalid of [
    row(-1),
    row(0),
    row(34, NaN),
    row(34, -1),
    row(34, 42, ""),
    { ...row(100), originalBytes: 3.5 },
  ]) {
    assert.throws(() => packSlot([invalid]), /Invalid packing row/);
  }
});
