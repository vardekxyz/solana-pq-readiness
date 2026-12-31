import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { checkBudget, reserve, rpcBatchSize } from "../src/budget.ts";
const policy = {
  projectId: "abc",
  cycleEnd: "2027-01-01",
  dailyBlocks: 100,
  totalCredits: 20000,
  grpcCredits: 10000,
  bufferCredits: 1000,
  reservePlanCredits: 10000,
};
const usage = {
  creditCycle: { end: policy.cycleEnd },
  credits: { laserstreamGrpc: 300 },
  creditsRemaining: 12000,
  creditsUsed: 1000,
};
const now = new Date("2026-12-01");
test("fail closed on changed cycle, exhausted reserve, missing telemetry or oversize batch", () => {
  checkBudget(policy, usage, 100, now);
  for (const u of [
    { ...usage, creditCycle: { end: "2027-02-01" } },
    { ...usage, creditsRemaining: 11000 },
    { ...usage, credits: { laserstreamGrpc: 9000 } },
    { ...usage, credits: { laserstreamGrpc: NaN } },
  ])
    assert.throws(() => checkBudget(policy, u, 100, now));
  assert.throws(() => checkBudget(policy, usage, 101, now));
  assert.throws(() => checkBudget(policy, usage, 1, new Date(policy.cycleEnd)));
});
test("daily reservations survive restarts and reject retries above the ceiling", () => {
  const db = new DatabaseSync(":memory:");
  try {
    reserve(db, "2026-12-01", 70, 100);
    assert.throws(() => reserve(db, "2026-12-01", 31, 100));
    reserve(db, "2026-12-01", 30, 100);
    reserve(db, "2026-12-02", 100, 100);
  } finally {
    db.close();
  }
});

test("shared project ceiling includes other products and fails closed", () => {
  for (const creditsUsed of [NaN, 19000, 20000])
    assert.throws(() => checkBudget(policy, { ...usage, creditsUsed }, 1, now));
  checkBudget(policy, { ...usage, creditsUsed: 18999 }, 1, now);
});

test("an interrupted weekly batch charges only the opened batch and can resume uncached slots", () => {
  const db = new DatabaseSync(":memory:");
  try {
    const open = (remaining: number) =>
      reserve(db, "rpc:2026-12-01", rpcBatchSize(remaining), 11000);
    open(10080);
    // 200 cached before interruption, 50 reserved but unfinished.
    for (let n = 10080 - 200; n > 0; n -= rpcBatchSize(n)) open(n);
    assert.equal(
      db.prepare("SELECT blocks FROM reservations").get()?.blocks,
      10130,
    );
  } finally {
    db.close();
  }
});
