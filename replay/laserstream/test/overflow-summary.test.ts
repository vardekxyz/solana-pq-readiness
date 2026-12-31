import { test } from "node:test";
import assert from "node:assert/strict";
import { summarizeOverflows } from "../src/overflow-summary.ts";
const row = {
  signers: 4,
  pqBytes: 16022,
  success: true,
  createCalls: 1,
  created: 1,
  createdMint: 1,
  oneOff: 1,
  tokenTags: [20],
  alt: 0,
  instructions: 3,
};
test("a signer slot at the exact cap counts only with a successful direct creation", () => {
  const summary = summarizeOverflows([
    row,
    { ...row, success: false },
    { ...row, pqBytes: 16023 },
    { ...row, createdMint: 0, created: 0 },
  ]);
  assert.equal(summary.candidateWithinLimit, 1);
  assert.equal(summary.candidateStillOver, 1);
  assert.equal(summary.noCandidate, 2);
  assert.equal(summary.balanceOnly, 1);
  assert.equal(summary.withInitializeMint, 4);
  assert.deepEqual(summary.signatureSlotLowerBound, {
    bySlots: [
      { slots: 1, count: 3 },
      { slots: 2, count: 1 },
    ],
    impossibleRetainingOne: 0,
  });
  assert.throws(() => summarizeOverflows([{ ...row, oneOff: 0 }]));
});
test("ordered direct token tags partition the sample without counting a transaction twice", () => {
  const summary = summarizeOverflows(
    [[8, 9, 8, 9], [8, 9], [15, 9], [3, 3, 9], [12, 9], [9, 8], []].map(
      (tokenTags) => ({ ...row, tokenTags }),
    ),
  );
  assert.equal(summary.count, 7);
  assert.equal(summary.families[0].name, "Burn + CloseAccount");
  assert.equal(summary.families[0].count, 2);
  assert.equal(
    summary.families.reduce((n, r) => n + r.count, 0),
    6,
  );
  assert.equal(summary.withCheckedTransferAndClose, 1);
  assert.deepEqual(summary.families[0].signatureSlotLowerBound, {
    bySlots: [{ slots: 1, count: 2 }],
    impossibleRetainingOne: 0,
  });
});

test("the byte lower bound distinguishes retaining a signer from removability", () => {
  const summary = summarizeOverflows([
    { ...row, signers: 2, pqBytes: 12300 },
    { ...row, signers: 2, pqBytes: 16023 },
    { ...row, signers: 4, pqBytes: 27225 },
  ]);
  assert.deepEqual(summary.signatureSlotLowerBound, {
    bySlots: [{ slots: 1, count: 1 }],
    impossibleRetainingOne: 2,
  });
});
