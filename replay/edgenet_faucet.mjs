// Explicit opt-in. The faucet is the only writer. Credentials never leave memory.
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { setTimeout as sleep } from "node:timers/promises";
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { postQuantum, classic, RPC, rpc } from "./edgenet.mjs";
import { simulate as replay } from "./edgenet_shapes.mjs";
import {
  client,
  matrix,
  simulate,
  blockhash as checkedHash,
} from "./edgenet_lab.mjs";
import current from "../node_modules/.cache/current-edgenet/scripts/current-edgenet.js";
import pda from "../node_modules/.cache/current-edgenet/lib/sdk/pda.js";

async function request(method, params) {
  assert(
    ["getBalance", "requestAirdrop", "simulateTransaction"].includes(method),
  );
  const reply = await rpc(method, params, {
    retries: 0,
    fetchImpl: (url, opts) => {
      assert.equal(url, RPC);
      return fetch(url, { ...opts, redirect: "error" });
    },
  }).catch(() => {
    throw new Error(method + " transport or RPC envelope failure");
  });
  assert(
    reply.id === 1 &&
      Object.hasOwn(reply, "result") !== Object.hasOwn(reply, "error"),
  );
  if (method === "simulateTransaction") {
    if (reply.error) {
      assert(Number.isSafeInteger(reply.error.code));
      return {
        error: {
          code: reply.error.code,
          message: "RPC refusal " + reply.error.code,
        },
      };
    }
    assert(
      Object.hasOwn(reply.result?.value ?? {}, "err"),
      "missing simulation outcome",
    );
  }
  return reply;
}
export async function fund(address, read, call, wait = sleep) {
  const account = pda.encodeBase58(address);
  const balance = async () =>
    (await call("getBalance", [account, { commitment: "confirmed" }])).result
      ?.value;
  assert.equal(await read("getGenesisHash"), current.CURRENT_GENESIS);
  assert.equal(await balance(), 0);
  const receipt = await call("requestAirdrop", [account, 10000000]);
  if (receipt.error)
    throw new Error("Edgenet faucet RPC code " + receipt.error.code);
  assert(
    typeof receipt.result === "string" &&
      /^[a-zA-Z0-9]{32,100}$/.test(receipt.result),
  );
  for (let i = 0; i < 20; i++) {
    await wait(1000);
    const amount = await balance();
    if (Number.isSafeInteger(amount) && amount >= 10000000)
      return {
        airdrop: receipt.result,
        observedLamports: amount,
        balancePolls: i + 1,
      };
  }
  throw new Error("faucet funding not confirmed");
}

export async function transfers(read, payers) {
  const hash = checkedHash(
    (await read("getLatestBlockhash", [{ commitment: "confirmed" }])).value
      .blockhash,
  );
  const rows = [];
  for (const signers of [
    [payers.ed],
    [payers.pq[0]],
    [...payers.pq],
    [payers.pq[0], payers.ed],
    [payers.ed, payers.pq[0]],
  ]) {
    const n = signers.length;
    const config = Buffer.alloc(8);
    config.writeUInt32LE(200000);
    config.writeUInt32LE(1 << 20, 4);
    const msg = new Uint8Array(
      Buffer.concat([
        Buffer.from([130, n, 0, 1, 12, 0, 0, 0]),
        hash,
        Buffer.from([1, n + 1]),
        ...signers.map((s) => s.address),
        Buffer.alloc(32),
        config,
        Buffer.from([n, 2, 12, 0, 0, 0, 2, 0, 0, 0]),
        Buffer.alloc(8),
      ]),
    );
    const wire = Buffer.concat([msg, ...signers.map((s) => s.sign(msg))]);
    rows.push({
      schemes: signers.map((s) => (s === payers.ed ? "Ed25519" : "ML-DSA-44")),
      messageBytes: msg.length,
      bytes: wire.length,
      ...(await simulate(read, wire)),
    });
  }
  return rows;
}
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(process.argv[1]).href
) {
  assert.deepEqual(process.argv.slice(2), ["--request-test-sol"]);
  const read = client([]);
  assert.equal(await read("getGenesisHash"), current.CURRENT_GENESIS);
  const version = await read("getVersion");
  const payers = {
    pq: [postQuantum(randomBytes(32)), postQuantum(randomBytes(32))],
    ed: classic(),
  };
  const emit = (row) => console.log(JSON.stringify(row));
  emit({
    schemaVersion: 1,
    version,
    genesis: current.CURRENT_GENESIS,
    started: new Date().toISOString(),
    scope:
      "Two faucet requests for test SOL. All benchmark transactions use simulateTransaction. Transfers are zero-lamport self-transfers.",
    notMeasured: [
      "on-chain execution or finality of benchmark transactions",
      "signature verification time",
      "validator throughput",
      "production program compatibility",
    ],
  });
  for (const payer of [payers.pq[0], payers.ed])
    emit(await fund(payer.address, read, request));
  emit({ transfers: await transfers(read, payers) });
  const boundaries = await matrix(read, payers);
  emit({ boundaries });
  assert.equal(
    boundaries.find((row) => row.test === "invalid signature control")?.outcome,
    "SignatureFailure",
    "failed control invalidates run",
  );
  const shapes = JSON.parse(
    readFileSync(new URL("./edgenet-shapes.in.json", import.meta.url)),
  );
  assert.equal(shapes.length, 80);
  let blockhash;
  for (const [i, shape] of shapes.entries()) {
    if (i % 20 === 0)
      blockhash = (
        await read("getLatestBlockhash", [{ commitment: "confirmed" }])
      ).value.blockhash;
    checkedHash(blockhash);
    await sleep(350);
    const result = await replay(shape, false, {
      payer: payers.pq[0],
      blockhash,
      rpc: request,
    });
    emit({ shape: result });
  }
  assert.equal(await read("getGenesisHash"), current.CURRENT_GENESIS);
  assert.deepEqual(await read("getVersion"), version);
  emit({ finished: new Date().toISOString() });
}
