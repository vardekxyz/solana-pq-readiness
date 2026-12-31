import assert from "node:assert/strict";
import { test } from "node:test";
import { classify, burnRows, mintEvidence } from "../src/token-overlap.ts";
import { b58decode } from "../src/base58.ts";
import { PROGRAMS } from "../src/model.ts";

test("rejects an instruction whose signer set cannot fit one batch", () => {
  assert.equal(classify([[1, 2, 3]], 4, 5, 0, 0, 3), "instructionTooLarge");
});

test("deduplicates signer and payer references in a single group", () => {
  assert.equal(
    classify(
      [
        [0, 1, 1, 3],
        [2, 3],
      ],
      3,
      5,
      0,
      0,
      3,
    ),
    "singleGroup",
  );
});

test("reports a transaction that fits as one group before overlap analysis", () => {
  assert.equal(
    classify(
      [
        [1, 3],
        [2, 4],
      ],
      3,
      5,
      0,
      0,
      3,
    ),
    "singleGroup",
  );
});

test("allows independent cuts when writable accounts do not repeat", () => {
  assert.equal(
    classify(
      [
        [1, 3],
        [2, 4],
      ],
      3,
      5,
      0,
      0,
      2,
    ),
    "avoidable",
  );
});

test("detects a repeated writable account forced across contiguous batches", () => {
  assert.equal(
    classify(
      [
        [1, 3],
        [2, 4],
        [1, 3],
      ],
      3,
      5,
      0,
      0,
      2,
    ),
    "forcedOverlap",
  );
});

test("counts ALT-backed writable accounts in overlap analysis", () => {
  assert.equal(
    classify(
      [
        [1, 3],
        [2, 3],
      ],
      3,
      3,
      0,
      1,
      2,
    ),
    "forcedOverlap",
  );
});

test("does not treat readonly accounts as writable overlap", () => {
  assert.equal(
    classify(
      [
        [1, 4],
        [2, 4],
      ],
      3,
      5,
      1,
      0,
      2,
    ),
    "avoidable",
  );
});

test("does not count the payer twice when it appears in each instruction", () => {
  assert.equal(
    classify(
      [
        [0, 1],
        [0, 2],
      ],
      3,
      3,
      0,
      0,
      2,
    ),
    "avoidable",
  );
});

test("an earlier cut can keep two references together when the longest prefix cannot", () => {
  assert.equal(classify([[1], [4], [2, 4]], 3, 5, 0, 0, 2), "avoidable");
});

test("loaded readonly references do not prevent cuts", () => {
  assert.equal(
    classify(
      [
        [1, 4],
        [2, 4],
      ],
      3,
      3,
      0,
      1,
      2,
    ),
    "avoidable",
  );
});

test("an impossible instruction takes precedence over an earlier shared account", () => {
  assert.equal(
    classify(
      [
        [1, 3],
        [2, 3],
        [1, 2],
      ],
      3,
      4,
      0,
      0,
      2,
    ),
    "instructionTooLarge",
  );
});

test("only exact direct burn layouts retain the non-signer mint position", () => {
  const keys = [
    new Uint8Array(32),
    new Uint8Array(32),
    new Uint8Array(32),
    b58decode(PROGRAMS["Token-2022"][0]!),
  ];
  const ix = (
    tag: number,
    length: number,
    programIdIndex = 3,
    accountIndexes = [0, 2, 1],
  ) => ({
    data: Uint8Array.of(tag, ...Array(length - 1).fill(0)),
    programIdIndex,
    accountIndexes,
  });
  assert.deepEqual(
    burnRows(
      [
        ix(8, 9),
        ix(15, 10),
        ix(9, 1),
        ix(8, 10),
        ix(15, 10, 0),
        ix(8, 9, 3, [1, 2]),
        ix(8, 9, 3, [2, 1, 0]),
      ],
      keys,
      2,
    ),
    [[0, 1, 2], [0, 1, 2], [0, 1], [0, 1], [0, 1], [1], [1, 0]],
  );
});

test("intersecting mint intervals can force a cut even when neither alone does", () => {
  const forced = (rows: number[][]) =>
    classify(rows, 4, 6, 0, 0, 3) === "forcedOverlap";
  assert.equal(
    mintEvidence(
      [
        [1, 4],
        [2, 5],
        [2, 4],
        [3, 5],
      ],
      4,
      forced,
    ),
    "multipleMintsNeeded",
  );
  assert.equal(
    mintEvidence([[1, 4], [2], [3, 4]], 4, forced),
    "oneMintSufficient",
  );
  assert.equal(
    mintEvidence(
      [
        [1, 4],
        [2, 4],
        [3, 5],
      ],
      4,
      forced,
    ),
    "other",
  );
});

test("mint attribution respects static readonly and loaded writable boundaries", () => {
  const keys = Array.from(
    { length: 7 },
    () => new Uint8Array(32) as Uint8Array,
  );
  keys[5] = b58decode(PROGRAMS["Token-2022"][0]!);
  const forced = (rows: number[][]) =>
    classify(rows, 3, 6, 2, 1, 2) === "forcedOverlap";
  function evidence(mint: number) {
    const instructions = [1, 2].map((authority) => ({
      programIdIndex: 5,
      accountIndexes: [3, mint, authority],
      data: Uint8Array.of(8, 1, 0, 0, 0, 0, 0, 0, 0),
    }));
    assert(forced(instructions.map((ix) => ix.accountIndexes)));
    return mintEvidence(burnRows(instructions, keys, 3), 3, forced);
  }
  assert.equal(evidence(4), "other");
  assert.equal(evidence(6), "oneMintSufficient");
});
