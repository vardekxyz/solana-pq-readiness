import { readFileSync } from "node:fs";
import { PROGRAMS } from "../src/model.ts";
import { b58decode } from "../src/base58.ts";
import { verifySelection } from "../src/token-volume.ts";
import assert from "node:assert/strict";
import { test } from "node:test";
import { observe, replay, summarize } from "../src/token-volume.ts";

test("one count per direct transaction, exact wire limit, and original outcome", () => {
  const row = {
    signers: 3,
    programs: ["Token-2022", "Token-2022"],
    succeeded: true,
    sizes: { all: 12288 },
  };
  for (const item of [
    null,
    { ...row, programs: [] },
    { ...row, sizes: { all: null } },
  ])
    assert.deepEqual(observe(item), []);
  const rows = [
    ...observe(row),
    ...observe({ ...row, sizes: { all: 12289 } }),
    ...observe({ ...row, succeeded: false, sizes: { all: 12290 } }),
  ];
  const report = summarize(rows, 3);
  assert.deepEqual(report.bySigner[2], {
    signers: 3,
    measured: 3,
    over12288: 2,
    successful: 2,
    successfulOver12288: 1,
  });
  assert.equal(report.bySigner[0]?.measured, 0);
});

test("replay rejects changed block identity and missing direct measurements", async () => {
  const pin = {
    slot: 486440000,
    blockhash: "pinned",
    measured: 1,
    over12288: 0,
  };
  const pairs = Array(10).fill({ top: pin, peer: pin });
  await assert.rejects(
    replay(pairs, async () => ({ blockhash: "changed", transactions: [] })),
    /finalized block mismatch/,
  );
  await assert.rejects(
    replay(pairs, async () => ({ blockhash: "pinned", transactions: [] })),
    /direct measurement mismatch/,
  );
});

test("frozen pair order and published signer counts", () => {
  const { pairs, top, peer } = JSON.parse(
    readFileSync(new URL("../token-volume.json", import.meta.url), "utf8"),
  );
  verifySelection(pairs);
  assert.throws(
    () => verifySelection([...pairs].reverse()),
    /unexpected volume selection/,
  );
  assert.deepEqual(
    [top.measured, top.over12288, peer.measured, peer.over12288],
    [1139, 196, 919, 10],
  );
  assert.deepEqual(top.bySigner[6], {
    signers: 7,
    measured: 190,
    over12288: 190,
    successful: 190,
    successfulOver12288: 190,
  });
  assert.equal(peer.bySigner[6].measured, 0);
});

test("replay decodes direct instructions across distinct pairs", async () => {
  const pin = (i: number) => ({
    slot: 486440000 + i,
    blockhash: String(i),
    measured: 1,
    over12288: 0,
  });
  const pairs = Array.from({ length: 10 }, (_, i) => ({
    top: pin(i * 2),
    peer: pin(i * 2 + 1),
  }));
  const raw = Buffer.from([
    1,
    ...Buffer.alloc(64),
    1,
    0,
    1,
    2,
    ...Buffer.alloc(32, 1),
    ...b58decode(PROGRAMS["Token-2022"][0]!),
    ...Buffer.alloc(32, 2),
    1,
    1,
    0,
    1,
    12,
  ]);
  const report = await replay(pairs, async (slot) => ({
    blockhash: String(slot - 486440000),
    transactions: [
      {
        transaction: [raw.toString("base64"), "base64"],
        version: "legacy",
        meta: {
          err: slot % 2 ? {} : null,
          preBalances: [1, 1],
          postBalances: [1, 1],
        },
      },
    ],
  }));
  assert.equal(report.top.measured, 10);
  assert.equal(report.top.successful, 10);
  assert.equal(report.peer.measured, 10);
  assert.equal(report.peer.successful, 0);
});
