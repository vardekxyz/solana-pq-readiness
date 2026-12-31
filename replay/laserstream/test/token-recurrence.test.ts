import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { verifySelection } from "../src/token-volume.ts";
import { describe, verifyFollowup } from "../src/token-recurrence.ts";

test("seven-signer concentration separates blocks, tags and original execution", () => {
  const row = { signers: 7, tag: 12, slot: 10, succeeded: true, over: true };
  const group = describe(
    [
      row,
      row,
      { ...row, slot: 12, tag: -1, succeeded: false },
      { ...row, slot: 11 },
      { ...row, slot: 11, signers: 8 },
    ],
    8,
  );
  assert.deepEqual(group.seven, {
    count: 4,
    blocks: 3,
    largestTwo: 3,
    slots: [
      { slot: 10, count: 2 },
      { slot: 11, count: 1 },
      { slot: 12, count: 1 },
    ],
    firstDirectTag: [
      { tag: -1, count: 1, successful: 0 },
      { tag: 12, count: 3, successful: 3 },
    ],
  });
  assert.equal(group.over12288, 5);
  assert.equal(group.successfulOver12288, 4);
  assert.equal(describe([{ ...row, signers: 4 }], 7).seven.blocks, 0);
});

test("replay pins the selected pairs and reconciles every group", () => {
  const { pairs, priorPairs, earlier, later } = JSON.parse(
    readFileSync(new URL("../token-recurrence.json", import.meta.url), "utf8"),
  );
  verifySelection(priorPairs);
  verifyFollowup(pairs);
  assert.deepEqual(
    [
      later.top.seven.count,
      later.peer.seven.count,
      later.top.four.count,
      later.peer.four.count,
    ],
    [0, 0, 232, 123],
  );
  assert.equal(later.top.four.blocks + later.peer.four.blocks, 9);
  assert.equal(later.top.four.largestTwo, 132);
  assert.equal(later.peer.four.largestTwo, 108);
  assert.throws(
    () => verifyFollowup([...pairs].reverse()),
    /unexpected follow-up/,
  );
  assert.equal(earlier.top.seven.count, 190);
  assert.equal(earlier.peer.seven.count, 0);
  assert.deepEqual(
    [
      later.top.measured,
      later.top.over12288,
      later.peer.measured,
      later.peer.over12288,
    ],
    [1079, 236, 616, 129],
  );
  for (const g of [earlier.top, earlier.peer, later.top, later.peer]) {
    for (const [signers, group] of [
      [4, g.four],
      [7, g.seven],
    ] as const) {
      assert.equal(g.bySigner[signers - 1].over12288, group.count);
      assert.equal(group.slots.length, group.blocks);
      for (const rows of [group.slots, group.firstDirectTag])
        assert.equal(
          rows.reduce((n: number, r: { count: number }) => n + r.count, 0),
          group.count,
        );
    }
  }
});
