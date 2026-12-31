// Fixed public Edgenet endpoint. No wallet files, airdrops or transaction submission.
import assert from "node:assert/strict";
import { setTimeout as sleep } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { RPC, decode58, postQuantum, classic } from "./edgenet.mjs";
import { boundaries } from "../compat/js/boundaries.mjs";
import current from "../node_modules/.cache/current-edgenet/scripts/current-edgenet.js";
import nonce from "../node_modules/.cache/nonce-reader/replay/nonce-wallet.js";

import pda from "../node_modules/.cache/current-edgenet/lib/sdk/pda.js";

export function blockhash(value) {
  assert(
    typeof value === "string" && /^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(value),
    "invalid blockhash",
  );
  const bytes = decode58(value);
  assert(
    bytes.length === 32 && pda.encodeBase58(bytes) === value,
    "noncanonical blockhash",
  );
  return bytes;
}

const methods = new Set([
  "getVersion",
  "getGenesisHash",
  "getSlot",
  "getBlock",
  "getLatestBlockhash",
  "simulateTransaction",
]);
export function client(metrics, fetchImpl = fetch, wait = sleep) {
  let id = 0;
  return async (method, params = []) => {
    assert(methods.has(method));
    await wait(250);
    const request = ++id;
    const start = performance.now();
    const response = await fetchImpl(RPC, {
      method: "POST",
      redirect: "error",
      signal: AbortSignal.timeout(15000),
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ jsonrpc: "2.0", id: request, method, params }),
    });
    assert(response.ok, method + " HTTP " + response.status);
    const body = await response.text();
    let result;
    try {
      result = JSON.parse(body);
    } catch {
      throw new Error(method + " invalid RPC JSON");
    }
    assert(
      result &&
        typeof result === "object" &&
        result.id === request &&
        result.jsonrpc === "2.0" &&
        Object.hasOwn(result, "result") !== Object.hasOwn(result, "error"),
    );
    if (Object.hasOwn(result, "error"))
      assert(
        Number.isSafeInteger(result.error?.code) &&
          typeof result.error.message === "string",
        "invalid RPC error",
      );
    metrics.push({
      method,
      ms: Math.round((performance.now() - start) * 100) / 100,
      jsonBytes: Buffer.byteLength(body),
      code: result.error?.code ?? null,
    });
    if (result.error) {
      if (
        method === "simulateTransaction" &&
        result.error.code === -32602 &&
        /too large|too long|size limit/i.test(result.error.message)
      )
        return { sizeRejected: true };
      throw new Error(method + " RPC error " + result.error.code);
    }
    return result.result;
  };
}

export async function sample(call, pinned, replay = false) {
  const slot = pinned ?? (await call("getSlot", [{ commitment: "finalized" }]));
  assert(Number.isSafeInteger(slot) && slot > 0);
  const blocks = [];
  for (const encoding of ["base64", "json", "jsonParsed"]) {
    const block = await call("getBlock", [
      slot,
      {
        encoding,
        transactionDetails: "full",
        maxSupportedTransactionVersion: 2,
        commitment: "finalized",
        rewards: false,
      },
    ]);
    assert(
      typeof block?.blockhash === "string" &&
        block.blockhash &&
        Array.isArray(block.transactions),
    );
    if (blocks.length) {
      assert.equal(block.blockhash, blocks[0].blockhash);
      assert.equal(block.transactions.length, blocks[0].transactions.length);
    }
    blocks.push(block);
  }
  const [base, json, parsed] = blocks;
  if (replay) {
    assert.equal(slot, current.CURRENT_SLOT);
    assert.equal(base.blockhash, current.CURRENT_BLOCKHASH);
    assert.equal(base.transactions.length, 3);
    assert(base.transactions.every((t) => t.version === 2));
  }
  const v2 = [];
  const wires = [];
  for (const [i, t] of base.transactions.entries()) {
    const j = json.transactions[i],
      p = parsed.transactions[i];
    assert.equal(j.version, t.version);
    assert.equal(p.version, t.version);
    if (t.version !== 2) continue;
    assert.equal(t.transaction[1], "base64");
    const displayed = j.transaction.signatures[0];
    assert.equal(displayed, p.transaction.signatures[0]);
    const { wire, txid } = current.verifyCurrentWire(
      t.transaction[0],
      displayed,
    );
    const row = { txid, bytes: wire.length };
    if (replay) {
      assert(
        !v2.some((r) => r.txid === txid),
        "duplicate reference transaction",
      );
      wires.push(wire);
      row.finalizedExecution = t.meta?.err === null ? "ok" : "failedOrUnknown";
      row.recordedUnits = t.meta?.computeUnitsConsumed ?? null;
      assert(
        row.recordedUnits === null ||
          (Number.isSafeInteger(row.recordedUnits) && row.recordedUnits >= 0),
      );
    }
    v2.push(row);
  }
  // Check all three encodings before starting any simulation.
  for (const [i, wire] of wires.entries()) {
    v2[i].originalLifetimeWithSignatureCheck = await simulate(call, wire);
    v2[i].replacedLifetimeWithoutSignatureCheck = await simulate(
      call,
      wire,
      true,
    );
  }
  return {
    slot,
    blockhash: base.blockhash,
    transactions: base.transactions.length,
    v2,
  };
}

export async function simulate(call, wire, replace = false) {
  const options = { sigVerify: !replace, replaceRecentBlockhash: replace };
  const result = await call("simulateTransaction", [
    Buffer.from(wire).toString("base64"),
    { encoding: "base64", ...options, commitment: "confirmed" },
  ]);
  if (result?.sizeRejected) return { ...options, outcome: "rpcSizeRejected" };
  const value = result?.value;
  assert(
    value &&
      Object.hasOwn(value, "err") &&
      Number.isSafeInteger(result.context?.slot) &&
      result.context.slot >= 0 &&
      (value.unitsConsumed == null ||
        (Number.isSafeInteger(value.unitsConsumed) &&
          value.unitsConsumed >= 0)),
  );
  const err = value.err;
  assert(
    err === null ||
      typeof err === "string" ||
      (typeof err === "object" &&
        !Array.isArray(err) &&
        Object.keys(err).length === 1),
  );
  const failure = typeof err === "string" ? err : Object.keys(err ?? {})[0];
  if (err !== null)
    assert(
      /^[A-Z][A-Za-z0-9]{0,63}$/.test(failure),
      "invalid simulation error",
    );
  return {
    ...options,
    outcome: err === null ? "simulated" : failure,
    slot: result.context.slot,
    units: value.unitsConsumed ?? null,
  };
}

export async function matrix(call, funded) {
  const hash = (await call("getLatestBlockhash", [{ commitment: "confirmed" }]))
    .value.blockhash;
  const recent = blockhash(hash);
  const results = [];
  async function run(test, signers, wire, messageBytes) {
    results.push({
      test,
      signers,
      messageBytes,
      bytes: wire.length,
      ...(await simulate(call, wire)),
    });
  }
  const pq =
    funded?.pq ?? [1, 2].map((n) => postQuantum(new Uint8Array(32).fill(n)));
  for (const b of boundaries.filter((b) => b.bytes <= 8193)) {
    const msg = Buffer.from(b.wire.slice(0, b.bytes - b.signers * 3734));
    recent.copy(msg, 8);
    for (let i = 0; i < b.signers; i++) pq[i].address.copy(msg, 42 + i * 32);
    const bytes = new Uint8Array(msg);
    const wire = Buffer.concat([
      msg,
      ...pq.slice(0, b.signers).map((s) => s.sign(bytes)),
    ]);
    assert.equal(wire.length, b.bytes);
    await run("ML-DSA-44", b.signers, wire, msg.length);
    if (b.bytes === 8192 && b.signers === 1) {
      const bad = Buffer.from(wire);
      bad[bad.length - 1] ^= 1;
      await run("invalid signature control", 1, bad, msg.length);
      const ed = funded?.ed ?? classic(new Uint8Array(32).fill(4));
      ed.address.copy(msg, 42);
      await run(
        "Ed25519 matched message length, shorter wire",
        1,
        Buffer.concat([msg, ed.sign(new Uint8Array(msg))]),
        msg.length,
      );
    }
  }
  if (funded) return results;
  for (const item of [
    await nonce.walletNonceFixture(),
    await nonce.walletNonceCoSigningFixture(),
    ...(await nonce.mixedNonceFixtures()).filter((x) => x.first === "payer"),
  ]) {
    await run(
      "synthetic lifetime / " + item.transaction,
      item.wire[1],
      item.wire,
    );
  }
  return results;
}

export async function runLab(call, count = 1, wait = sleep) {
  assert(Number.isInteger(count) && count >= 1 && count <= 12);
  const started = new Date().toISOString();
  const genesis = await call("getGenesisHash");
  assert.equal(
    genesis,
    current.CURRENT_GENESIS,
    "Edgenet changed, review before testing",
  );
  const version = await call("getVersion");
  assert(
    typeof version?.["solana-core"] === "string" &&
      version["solana-core"].length > 0,
    "missing node version",
  );
  const reference = await sample(call, current.CURRENT_SLOT, true);
  assert.equal(reference.blockhash, current.CURRENT_BLOCKHASH);
  assert.equal(reference.v2.length, 3);
  const blocks = [await sample(call)];
  const simulations = await matrix(call);
  assert.equal(
    simulations.find((r) => r.test === "invalid signature control")?.outcome,
    "SignatureFailure",
    "invalid signature control failed",
  );
  for (let i = 1; i < count; i++) {
    await wait(30000);
    blocks.push(await sample(call));
  }
  assert.equal(await call("getGenesisHash"), genesis);
  assert.deepEqual(await call("getVersion"), version);
  return {
    schemaVersion: 1,
    scope:
      "Edgenet simulations and finalized block reads. Replaced lifetimes skip signature checking. Synthetic nonce controls have no initialized nonce account.",
    notMeasured: [
      "transaction landing",
      "durable nonce execution",
      "validator throughput or I/O",
      "hardware wallet memory",
    ],
    started,
    finished: new Date().toISOString(),
    genesis,
    version,
    reference,
    blocks,
    simulations,
  };
}
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  assert(
    process.argv[2] === "--rpc" && process.argv.length <= 4,
    "use --rpc [sample-count] to contact Edgenet",
  );
  const metrics = [];
  const result = await runLab(client(metrics), Number(process.argv[3] ?? 1));
  console.log(JSON.stringify({ ...result, metrics }, null, 2));
}
