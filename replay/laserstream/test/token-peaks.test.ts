import assert from "node:assert/strict";
import { test } from "node:test";
import { readWithBackoff, summarizePeak } from "../src/token-peaks.ts";

test("peak report preserves aggregate counts without transaction identifiers", () => {
  const report = summarizePeak(
    [
      {
        messageBytes: 300,
        oneOff: 0,
        unfunded: 0,
        slot: 1,
        count: 2,
        signers: 12,
        tag: 12,
        succeeded: true,
      },
      {
        messageBytes: 300,
        oneOff: 0,
        unfunded: 0,
        slot: 2,
        count: 1,
        signers: 4,
        tag: 9,
        succeeded: false,
      },
    ],
    [
      { slot: 1, blockhash: "a" },
      { slot: 2, blockhash: "b" },
    ],
  );
  assert.equal(report.over12288, 3);
  assert.deepEqual(report.signerCounts, [
    { signers: 4, count: 1, successful: 0 },
    { signers: 12, count: 2, successful: 2 },
  ]);
  assert.deepEqual(report.firstTokenInstruction, [
    { tag: 9, count: 1 },
    { tag: 12, count: 2 },
  ]);
  assert.deepEqual(report.outcomes, { successful: 2, failed: 1 });
  assert.throws(() =>
    summarizePeak(
      [
        {
          messageBytes: 300,
          oneOff: 0,
          unfunded: 0,
          slot: 1,
          count: 0,
          signers: 1,
          tag: 0,
          succeeded: true,
        },
      ],
      [],
    ),
  );
});

test("public replay respects rate limits and bounds transient retries", async () => {
  const delays: number[] = [];
  const wait = async (ms: number) => {
    delays.push(ms);
  };
  const responses = [
    new Response(null, { status: 429, headers: { "Retry-After": "10" } }),
    new Response(null, { status: 503 }),
    new Response("ok"),
  ];
  const result = await readWithBackoff(async () => responses.shift()!, wait);
  assert.equal(await result.text(), "ok");
  assert.deepEqual(delays, [10000, 6000]);
  delays.length = 0;
  await assert.rejects(
    readWithBackoff(async () => new Response(null, { status: 400 }), wait),
    /400/,
  );
  await assert.rejects(
    readWithBackoff(
      async () =>
        new Response(null, { status: 429, headers: { "Retry-After": "120" } }),
      wait,
    ),
    /longer pause/,
  );
  assert.deepEqual(delays, []);
  await assert.rejects(
    readWithBackoff(async () => new Response(null, { status: 429 }), wait),
    /429/,
  );
  assert.deepEqual(delays, [3000, 6000, 12000]);
});

test("mixed signer capacity keeps Ed25519 bytes at the exact cap and one byte over", () => {
  const row = {
    slot: 1,
    count: 2,
    signers: 4,
    tag: 12,
    succeeded: true,
    messageBytes: 12288 - 3 * 3734 - 65,
    oneOff: 1,
    unfunded: 0,
  };
  const { mixed } = summarizePeak(
    [
      row,
      { ...row, count: 1, messageBytes: row.messageBytes + 1, unfunded: 1 },
    ],
    [],
  );
  assert.equal(mixed.newlyFundedFit, 2);
  assert.equal(mixed.zeroPreBalanceFit, 3);
  assert.deepEqual(mixed.capacity, [
    { signers: 4, maxPQ: 2, count: 1 },
    { signers: 4, maxPQ: 3, count: 2 },
  ]);
});
