import { DatabaseSync } from "node:sqlite";
import {
  readFileSync,
  writeFileSync,
  existsSync,
  mkdirSync,
  renameSync,
} from "node:fs";
import { authorize, rpcBatchSize } from "./budget.ts";
import { rpcCall, transactionInput, type RpcTransaction } from "./rpc.ts";
import { measureTx, PROGRAMS } from "./model.ts";
import { decodeWireTransaction, eq } from "./wire.ts";
import { b58decode } from "./base58.ts";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";

const token = b58decode(PROGRAMS["Token-2022"][0]),
  system = new Uint8Array(32);
const checks = [
  "Ed25519SigVerify111111111111111111111111111",
  "KeccakSecp256k11111111111111111111111111111",
  "Secp256r1SigVerify1111111111111111111111111",
].map((k) => b58decode(k));
function bucket(signature: string) {
  let hash = 2166136261;
  for (const c of signature) hash = Math.imul(hash ^ c.charCodeAt(0), 16777619);
  return (hash >>> 0) % 100;
}
type FeeInput = RpcTransaction & { meta: { fee: number } };
type Target = {
  slot: number;
  measured: number;
  over8192: number;
  over12288: number;
  observedCu: number;
  fees: boolean;
  weekly: boolean;
};
export async function collect(t: Target) {
  const b = await rpcCall<{ transactions: FeeInput[] }>("getBlock", [
    t.slot,
    {
      encoding: "base64",
      maxSupportedTransactionVersion: 1,
      transactionDetails: "full",
      rewards: false,
      commitment: "finalized",
    },
  ]);
  const overs = [],
    fees = [];
  let measured = 0,
    over8192 = 0,
    cuTotal = 0;
  for (const [i, input] of b.transactions.entries()) {
    const tx = transactionInput(input, t.slot);
    const m = measureTx(i, tx, "instructions");
    if (!m) continue;
    const pqBytes = m.sizes.all,
      cu = tx.meta.computeUnitsConsumed;
    if (pqBytes === null || cu === undefined)
      throw Error("Missing observation");
    measured++;
    cuTotal += cu;
    over8192 += Number(pqBytes > 8192);
    if (pqBytes <= 12288 && !t.fees) continue;
    const d = decodeWireTransaction(tx.raw, tx.rpcVersion);
    const keys = [
      ...d.staticKeys,
      ...tx.meta.loadedWritable,
      ...tx.meta.loadedReadonly,
    ];
    let signatures = m.signers;
    const created = new Set<number>(),
      mint = new Set<number>(),
      tags: number[] = [];
    let createCalls = 0;
    for (const ix of d.instructions) {
      const p = keys[ix.programIdIndex],
        data = ix.data;
      if (checks.some((k) => eq(k, p))) signatures += data[0] ?? 0;
      if (
        eq(system, p) &&
        data.length === 52 &&
        data.slice(0, 4).every((n) => n === 0)
      ) {
        createCalls++;
        const dest = ix.accountIndexes[1];
        if (
          dest > 0 &&
          dest < m.signers &&
          Number(tx.meta.preBalances[dest]) === 0 &&
          Number(tx.meta.postBalances[dest]) > 0
        )
          created.add(dest);
      }
      if (eq(token, p)) {
        const tag = data[0] ?? -1;
        tags.push(tag);
        if (tag === 0 || tag === 20) mint.add(ix.accountIndexes[0]);
      }
    }
    if (t.fees)
      fees.push({
        bucket: bucket(m.signature),
        originalBytes: m.originalBytes,
        pqBytes,
        cu,
        fee: input.meta.fee,
        signatures,
      });
    if (pqBytes > 12288)
      overs.push({
        signers: m.signers,
        pqBytes,
        success: m.succeeded,
        createCalls,
        created: created.size,
        createdMint: [...created].filter((k) => mint.has(k)).length,
        oneOff: m.oneOffSigners,
        tokenTags: tags,
        alt: m.altAddressesInlined,
        instructions: m.instructions,
      });
  }
  if (
    measured !== t.measured ||
    over8192 !== t.over8192 ||
    overs.length !== t.over12288 ||
    cuTotal !== t.observedCu
  )
    throw Error("Snapshot mismatch");
  return { slot: t.slot, weekly: t.weekly, overs, fees };
}
export type Evidence = Awaited<ReturnType<typeof collect>>;
export const reference = "4313c947488f80cc4816243127314ffa88bac605";
export function original(file: string, hash: string) {
  const buf = execFileSync("git", ["show", reference + ":public/" + file], {
    maxBuffer: 4_000_000,
  });
  if (createHash("sha256").update(buf).digest("hex") !== hash)
    throw Error("Reference mismatch");
  return buf.toString();
}
export function inputs() {
  const week = JSON.parse(
    original(
      "mainnet-week.json",
      "bd6d037963d4e1f1ef6fb40f5ca973242791e849b3140240d855223fca63d670",
    ),
  );
  const csv = original("mainnet-week-slots.csv", week.provenance.csvSha256);
  const constrained = new Set<number>(
    week.packingOutcomes.flatMap((c: { constrained: { slot: number }[] }) =>
      c.constrained.map((b) => b.slot),
    ),
  );
  const targets: Target[] = [];
  for (const line of csv.trim().split("\n").slice(1)) {
    const [slot, , , unencodable, measured, over8192, over12288, observedCu] =
      line.split(",").map(Number);
    if (unencodable) throw Error("Unexpected unencodable sample");
    if (over12288 || constrained.has(slot))
      targets.push({
        slot,
        measured,
        over8192,
        over12288,
        observedCu,
        fees: constrained.has(slot),
        weekly: true,
      });
  }
  const stream = JSON.parse(
    original(
      "laserstream.json",
      "e4a32e0a2564f566231a6c5df4b705a07cb551b817d605d308de7e604cb1b43d",
    ),
  );
  for (const r of stream.slots)
    targets.push({ ...r, fees: true, weekly: false });
  if (
    targets.length !== 6168 ||
    new Set(targets.map((r) => r.slot)).size !== targets.length
  )
    throw Error("Invalid target list");
  return targets.sort(
    (a, b) => Number(b.fees) - Number(a.fees) || a.slot - b.slot,
  );
}
export async function fetchInputs() {
  const db = new DatabaseSync("out/mainnet.sqlite");
  const dir = "out/forensics-v1/";
  mkdirSync(dir, { recursive: true });
  try {
    const pending = inputs().filter((t) => !existsSync(dir + t.slot + ".json"));
    let done = 0,
      errors = 0;
    console.log("Pending", pending.length);
    while (pending.length && errors < 10) {
      const tasks = pending.splice(0, rpcBatchSize(pending.length));
      await authorize(db, tasks.length, false, "week");
      async function worker() {
        while (tasks.length && errors < 10) {
          const t = tasks.shift()!;
          try {
            const data = await collect(t);
            const file = dir + t.slot + ".json";
            writeFileSync(file + ".tmp", JSON.stringify(data));
            renameSync(file + ".tmp", file);
            if (++done % 100 === 0) console.log("Checked", done);
          } catch {
            errors++;
            console.log("Failed slot", t.slot);
          }
        }
      }
      await Promise.all(Array.from({ length: 16 }, worker));
    }
    if (errors) throw Error("Incomplete input");
  } finally {
    db.close();
  }
}
