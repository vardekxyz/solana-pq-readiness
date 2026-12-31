import assert from "node:assert/strict";
import { test } from "node:test";
import { compareSlotCoverage } from "../src/slot-coverage.ts";

test("slot coverage separates RPC-returned and journal-observed slots", () => {
  assert.deepEqual(compareSlotCoverage([10, 11, 14], [10, 11, 12, 14], 10, 14), {
    firstSlot: 10,
    lastSlot: 14,
    sampled: 3,
    returned: 4,
    returnedNotSampled: 1,
    sampledNotReturned: 0,
    notReturned: 1,
    longestRun: { firstSlot: 10, lastSlot: 11, blocks: 2 },
  });
});

test("slot coverage omits a run when the journal has slots absent from RPC", () => {
  assert.deepEqual(compareSlotCoverage([10, 11, 12], [10, 12], 10, 12), {
    firstSlot: 10,
    lastSlot: 12,
    sampled: 3,
    returned: 2,
    returnedNotSampled: 0,
    sampledNotReturned: 1,
    notReturned: 1,
  });
});

test("the longest run follows consecutive RPC responses", () => {
  assert.deepEqual(compareSlotCoverage([10, 14, 15], [10, 14, 15], 10, 15), {
    firstSlot: 10,
    lastSlot: 15,
    sampled: 3,
    returned: 3,
    returnedNotSampled: 0,
    sampledNotReturned: 0,
    notReturned: 3,
    longestRun: { firstSlot: 10, lastSlot: 15, blocks: 3 },
  });
});

test("slot coverage rejects ambiguous ranges and slot sequences", () => {
  assert.throws(
    () => compareSlotCoverage([10, 10], [10], 10, 10),
    /strictly increasing/,
  );
  assert.throws(
    () => compareSlotCoverage([], [], 10, 500_010),
    /at most 500,000/,
  );
  assert.throws(
    () => compareSlotCoverage([9], [], 10, 10),
    /in range/,
  );
});
