import assert from "node:assert/strict";
import { test } from "node:test";
import { recordFloor, splitFloor } from "../src/token-split.ts";

test("greedy floor preserves payer, deduplicates signers and keeps order", () => {
  assert.deepEqual(splitFloor(5, [[1, 1], [2], [1]], 2), {
    batches: 3,
    impossible: false,
  });
  assert.deepEqual(splitFloor(5, [[1], [2], [1]], 3), {
    batches: 1,
    impossible: false,
  });
  assert.deepEqual(splitFloor(3, [[1, 2]], 2), {
    batches: null,
    impossible: true,
  });
});

test("signature-only floor ignores account indexes outside required signers", () => {
  assert.deepEqual(splitFloor(2, [[1, 2, 255], []], 2), {
    batches: 1,
    impossible: false,
  });
  assert.deepEqual(splitFloor(1, [[], []], 1), {
    batches: 1,
    impossible: false,
  });
});

test("greedy batches agree with exhaustive optimum for short ordered inputs", () => {
  const cases = [
    [[1], [2], [1]],
    [[1], [2], [3]],
    [[1, 2], [2], [1]],
    [[], [1], [], [2]],
  ];
  for (const rows of cases) {
    const result = splitFloor(4, rows, 3);
    assert.equal(result.impossible, false);
    let best = Infinity;
    for (let mask = 0; mask < 1 << (rows.length - 1); mask++) {
      let ok = true;
      let required = new Set<number>([0]);
      let batches = 1;
      for (let i = 0; i < rows.length; i++) {
        for (const index of rows[i]!)
          if (Number.isInteger(index) && index >= 0 && index < 4)
            required.add(index);
        if (required.size > 3) ok = false;
        if (i < rows.length - 1 && mask & (1 << i)) {
          batches++;
          required = new Set<number>([0]);
        }
      }
      if (ok) best = Math.min(best, batches);
    }
    assert.equal(result.batches, best);
  }
});

test("summary separates impossible instructions from batch histogram", () => {
  const target = {
    transactions: 0,
    impossible: 0,
    batches: {},
    multiInstruction: 0,
  };
  recordFloor(target, 3, [[1], [2]], 2);
  recordFloor(target, 3, [[1, 2]], 2);
  assert.deepEqual(target, {
    transactions: 2,
    impossible: 1,
    batches: { "2": 1 },
    multiInstruction: 1,
  });
});
