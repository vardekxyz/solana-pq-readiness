import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

test("frozen stress targets reconcile every block's transaction and fee totals", () => {
  const read = (file: string) =>
    JSON.parse(readFileSync(new URL(file, import.meta.url), "utf8"));
  const manifest = read("../fixtures/fee-targets.json");
  const result = read("../../../public/fee-stress.json");
  assert.equal(
    createHash("sha256").update(JSON.stringify(manifest)).digest("hex"),
    result.manifestSha256,
  );
  assert.equal(result.observedBlocks, 37000);
  assert.equal(result.perSlot.length, 113);
  assert.equal(manifest.selected.length, result.perSlot.length);
  let previous = result.firstSlot - 1;
  const counts = Array(8).fill(0);
  let rows = 0;
  for (const [i, b] of result.perSlot.entries()) {
    const t = manifest.selected[i];
    assert.ok(b.slot > previous && b.slot <= result.lastSlot);
    previous = b.slot;
    assert.equal(b.slot, t.slot);
    assert.equal(b.baseline.packed, t.measured);
    rows += t.measured;
    assert.equal(b.baseline.packedCu, t.observedCu);
    assert.equal(b.cases.length, 8);
    let constrained = false;
    for (const [j, c] of b.cases.entries()) {
      const { overCap, cuLimited, byteLimited } = c.excluded;
      assert.equal(c.packed + overCap + cuLimited + byteLimited, t.measured);
      assert.equal(
        c.leaderLamports +
          c.excludedLamports.overCap +
          c.excludedLamports.cuLimited +
          c.excludedLamports.byteLimited,
        b.baseline.leaderLamports,
      );
      if (result.scenarios[j].adoption === 100)
        assert.equal(
          overCap,
          result.scenarios[j].cap === 8192 ? t.over8192 : t.over12288,
        );
      if (byteLimited || cuLimited) constrained = true;
      if (byteLimited) counts[j]++;
    }
    assert.ok(constrained);
  }
  assert.equal(rows, result.rows);
  assert.deepEqual(counts, [0, 0, 0, 0, 1, 1, 98, 113]);
});
