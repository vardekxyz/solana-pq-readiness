import { DatabaseSync } from "node:sqlite";
import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { createHash } from "node:crypto";
import assert from "node:assert/strict";

import { b58decode } from "./base58.ts";
import { authorize } from "./budget.ts";
import { measureTx, PROGRAMS } from "./model.ts";
import { decodeWireTransaction, eq } from "./wire.ts";
import { rpcCall, transactionInput, type RpcTransaction } from "./rpc.ts";
const args = process.argv.slice(2);
const paired = args.length === 1 && args[0] === "--fetch";
const third =
  args.length === 2 && args[0] === "--third" && args[1] === "--fetch";
if (!paired && !third)
  throw Error("Use --fetch, optionally preceded by --third");
const study = third ? "third" : "paired";
const dir = study === "third" ? "out/token-third-study/" : "out/token-study/";
mkdirSync(dir, { recursive: true, mode: 0o700 });
const sha = (s: string) => createHash("sha256").update(s).digest("hex");
const tok = b58decode(PROGRAMS["Token-2022"][0]);
const PAIRED_MANIFEST_SHA256 =
  "06b0fdbbc876d2fb26fe9d9e2dc9cd5af9f0f86fccbdab7a3bd0477476a64a02";
const THIRD_MANIFEST_SHA256 =
  "f1f5b1719f03abf25cbc7fb87526a9da4dceb0387c2323ccf0b976b44dec2138";

const expected: [number, string][] = JSON.parse(
  readFileSync(
    new URL(
      study === "third"
        ? "../fixtures/token-third-slots.json"
        : "../fixtures/token-slots.json",
      import.meta.url,
    ),
    "utf8",
  ),
);
assert.equal(expected.length, study === "third" ? 100 : 200);
assert(
  expected.every(
    ([slot, digest]) =>
      Number.isSafeInteger(slot) && /^[a-f0-9]{64}$/.test(digest),
  ),
);
assert.equal(
  sha(JSON.stringify(expected)),
  study === "third" ? THIRD_MANIFEST_SHA256 : PAIRED_MANIFEST_SHA256,
);

const samples = expected.map(([s]) => s);
const pins = new Map(expected);
const manifest = JSON.stringify(samples);
if (existsSync(dir + "slots.json"))
  assert.equal(readFileSync(dir + "slots.json", "utf8"), manifest);
else writeFileSync(dir + "slots.json", manifest, { flag: "wx" });
const pending = samples.filter((s) => {
  if (!existsSync(dir + s + ".json")) return true;
  assert.equal(
    sha(readFileSync(dir + s + ".json", "utf8")),
    pins.get(s),
    "Changed cached sample",
  );
  return false;
});
if (pending.length) {
  // The journal tracks RPC reservations. The manifest pins the study inputs.
  const db = new DatabaseSync("out/mainnet.sqlite", { timeout: 5000 });
  try {
    await authorize(db, pending.length, false, "week");
  } finally {
    db.close();
  }
}
let n = 0;
for (const slot of pending) {
  const b = await rpcCall<{
    blockhash: string;
    transactions: RpcTransaction[];
  }>(
    "getBlock",
    [
      slot,
      {
        encoding: "base64",
        maxSupportedTransactionVersion: 1,
        transactionDetails: "full",
        rewards: false,
        commitment: "finalized",
      },
    ],
    1,
  );

  const rows = [];
  for (const [i, t] of b.transactions.entries()) {
    const tx = transactionInput(t, slot),
      m = measureTx(i, tx, "instructions");
    if (!m) continue;
    assert(m.sizes.all !== null);
    const d = decodeWireTransaction(tx.raw, tx.rpcVersion);
    const keys = [
      ...d.staticKeys,
      ...tx.meta.loadedWritable,
      ...tx.meta.loadedReadonly,
    ];
    const tags = d.instructions.flatMap((ix, j) =>
      eq(keys[ix.programIdIndex], tok) ? [[j, ix.data[0] ?? -1]] : [],
    );
    const {
      signers,
      version,
      oneOffSigners,
      unfundedSigners,
      messageBytes,
      altAddressesInlined,
      succeeded,
      programs,
    } = m;
    rows.push({
      signers,
      version,
      oneOffSigners,
      unfundedSigners,
      messageBytes,
      altAddressesInlined,
      succeeded,
      programs,
      tags,
      bytes: m.sizes.all,
    });
  }
  const artifact = JSON.stringify({ slot, hash: b.blockhash, rows });
  assert.equal(
    sha(artifact),
    pins.get(slot),
    "Frozen block or derived rows changed",
  );
  writeFileSync(dir + slot + ".json", artifact, { flag: "wx", mode: 0o600 });
  if (++n % 20 === 0) console.log(n, "verified");
}
