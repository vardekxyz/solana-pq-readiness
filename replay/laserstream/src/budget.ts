import { readFileSync } from "node:fs";
import type { DatabaseSync } from "node:sqlite";

export interface Budget {
  projectId: string;
  cycleEnd: string;
  dailyBlocks: number;
  dailyRpcTargets?: number;
  totalCredits: number;
  grpcCredits: number;
  bufferCredits: number;
  reservePlanCredits: number;
}
export interface Usage {
  creditCycle: { end: string };
  credits: { laserstreamGrpc: number };
  creditsRemaining: number;
  creditsUsed: number;
}
export function checkBudget(
  policy: Budget,
  usage: Usage,
  blocks: number,
  now: Date,
) {
  if (
    !/^\d{4}-\d{2}-\d{2}$/.test(policy.cycleEnd) ||
    !Number.isFinite(Date.parse(policy.cycleEnd)) ||
    policy.cycleEnd !== usage.creditCycle.end ||
    now.getTime() >= Date.parse(policy.cycleEnd)
  )
    throw Error("Credit cycle changed or budget expired");
  const used = usage.credits.laserstreamGrpc;
  if (
    ![
      policy.dailyBlocks,
      policy.totalCredits,
      policy.grpcCredits,
      policy.bufferCredits,
      policy.reservePlanCredits,
      blocks,
    ].every((n) => Number.isSafeInteger(n) && n > 0) ||
    ![used, usage.creditsUsed, usage.creditsRemaining].every(
      (n) => Number.isFinite(n) && n >= 0,
    )
  )
    throw Error("Invalid budget or usage");
  if (blocks > policy.dailyBlocks) throw Error("Daily block budget exceeded");
  if (
    usage.creditsUsed + policy.bufferCredits >= policy.totalCredits ||
    used + policy.bufferCredits >= policy.grpcCredits ||
    usage.creditsRemaining <= policy.reservePlanCredits + policy.bufferCredits
  )
    throw Error("Insufficient credit headroom");
}

// Reserve the whole batch before subscribing. Failed or interrupted runs also
// consume the reservation, so a restart cannot silently repeat a paid run.
export function reserve(
  db: DatabaseSync,
  day: string,
  blocks: number,
  limit: number,
) {
  db.exec(
    "CREATE TABLE IF NOT EXISTS reservations(day TEXT PRIMARY KEY,blocks INTEGER NOT NULL)",
  );
  const result = db
    .prepare(
      "INSERT INTO reservations VALUES(?,?) ON CONFLICT(day) DO UPDATE SET blocks=blocks+excluded.blocks WHERE blocks+excluded.blocks<=?",
    )
    .run(day, blocks, limit);
  if (result.changes !== 1) throw Error("Daily block budget exceeded");
}

export async function authorize(
  db: DatabaseSync,
  blocks: number,
  checkOnly: boolean,
  mode: "stream" | "week" = "stream",
) {
  let policy: Budget;
  try {
    policy = JSON.parse(readFileSync("out/budget.json", "utf8"));
  } catch {
    // SyntaxError can quote the offending input, including operator settings.
    throw Error("Missing or unreadable local budget policy");
  }
  const key = process.env.HELIUS_API_KEY;
  if (!key || !/^[-a-zA-Z0-9]+$/.test(policy.projectId))
    throw Error("Missing key or invalid project ID");
  if (Date.now() >= Date.parse(policy.cycleEnd)) throw Error("Budget expired");
  const url = new URL(
    "https://admin-api.helius.xyz/v0/admin/projects/" +
      policy.projectId +
      "/usage",
  );
  url.searchParams.set("api-key", key);
  let usage: Usage;
  try {
    const response = await fetch(url, {
      signal: AbortSignal.timeout(15000),
      redirect: "error",
    });
    if (!response.ok) throw Error();
    usage = (await response.json()) as Usage;
  } catch {
    throw Error("Unable to confirm project usage");
  }
  const now = new Date();
  if (mode === "week") {
    if (!policy.dailyRpcTargets)
      throw Error("Weekly sampler requires dailyRpcTargets");
    policy.dailyBlocks = policy.dailyRpcTargets;
  }
  checkBudget(policy, usage, blocks, now);
  if (!checkOnly)
    reserve(
      db,
      (mode === "week" ? "rpc:" : "") + now.toISOString().slice(0, 10),
      blocks,
      policy.dailyBlocks,
    );
  console.log("Usage check passed within configured policy.");
}

export const rpcBatchSize = (remaining: number) => Math.min(250, remaining);
