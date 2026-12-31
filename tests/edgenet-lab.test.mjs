import test from "node:test";
import assert from "node:assert/strict";
import {
  matrix,
  sample,
  runLab,
  simulate,
  client,
} from "../replay/edgenet_lab.mjs";
import sdk from "../node_modules/.cache/nonce-reader/lib/sdk/txv2.js";

test("the public client blocks writes before network access", async () => {
  await assert.rejects(client([])("sendTransaction"));
  await assert.rejects(client([])("requestAirdrop"));
  await assert.rejects(
    runLab(async () => "wrong"),
    /genesis|changed/,
  );
  await assert.rejects(runLab(async () => assert.fail(), 13));
});
test("signed matrix includes both sides, a broken signature and four nonce controls", async () => {
  const rows = await matrix(async (method, params) => {
    if (method === "getLatestBlockhash")
      return { value: { blockhash: "11111111111111111111111111111111" } };
    assert.equal(method, "simulateTransaction");
    assert.equal(params[1].sigVerify, true);
    const bytes = Buffer.from(params[0], "base64");
    if (bytes.length > 8192) return { sizeRejected: true };
    const valid = sdk.verifyTransactionV2Signatures(
      sdk.deserializeTransactionV2(new Uint8Array(bytes)),
    ).valid;
    return {
      context: { slot: 1 },
      value: {
        err: valid ? "InvalidAccountForFee" : "SignatureFailure",
        unitsConsumed: 0,
      },
    };
  });
  assert.deepEqual(
    rows.filter((r) => r.test === "ML-DSA-44").map((r) => [r.bytes, r.signers]),
    [8191, 8192, 8193].flatMap((b) => [
      [b, 1],
      [b, 2],
    ]),
  );
  assert.deepEqual(
    rows.filter((r) => r.outcome === "SignatureFailure").map((r) => r.test),
    ["invalid signature control"],
  );
  assert.equal(rows.filter((r) => r.outcome === "rpcSizeRejected").length, 2);
  assert.equal(rows.filter((r) => r.test.includes("nonce")).length, 4);
});
test("failure to obtain a result is never a successful simulation", async () => {
  await assert.rejects(
    simulate(async () => ({ context: { slot: 1 }, value: {} }), [0]),
  );
  const s = await simulate(
    async (_, params) => {
      assert.equal(params[1].sigVerify, false);
      assert.equal(params[1].replaceRecentBlockhash, true);
      return {
        context: { slot: 10 },
        value: { err: { InstructionError: [0, "Custom"] } },
      };
    },
    [0],
    true,
  );
  assert.equal(s.outcome, "InstructionError");
});
test("a fresh empty block is valid but gives zero V2 coverage", async () => {
  const read = async (m) =>
    m === "getSlot" ? 10 : { blockhash: "abc", transactions: [] };
  assert.deepEqual((await sample(read)).v2, []);
  let n = 0;
  await assert.rejects(
    sample(async (m) =>
      m === "getSlot" ? 10 : { blockhash: String(++n), transactions: [] },
    ),
  );
});

import { fund, transfers } from "../replay/edgenet_faucet.mjs";
import { classic, postQuantum } from "../replay/edgenet.mjs";
import current from "../node_modules/.cache/current-edgenet/scripts/current-edgenet.js";
test("no faucet request on a changed network or a nonempty account", async () => {
  const address = new Uint8Array(32);
  await assert.rejects(
    fund(
      address,
      async () => "wrong",
      async () => assert.fail(),
    ),
  );
  const calls = [];
  await assert.rejects(
    fund(
      address,
      async () => current.CURRENT_GENESIS,
      async (method) => {
        calls.push(method);
        return { result: { value: 1 } };
      },
    ),
  );
  assert.deepEqual(calls, ["getBalance"]);
});
test("five funded transfer shapes verify locally and simulate only", async () => {
  const accounts = {
    pq: [1, 2].map((n) => postQuantum(new Uint8Array(32).fill(n))),
    ed: classic(new Uint8Array(32).fill(3)),
  };
  const result = await transfers(async (method, params) => {
    if (method === "getLatestBlockhash")
      return { value: { blockhash: "11111111111111111111111111111111" } };
    assert.equal(method, "simulateTransaction");
    const tx = sdk.deserializeTransactionV2(
      new Uint8Array(Buffer.from(params[0], "base64")),
    );
    assert(sdk.verifyTransactionV2Signatures(tx).valid);
    return { context: { slot: 1 }, value: { err: null, unitsConsumed: 150 } };
  }, accounts);
  assert.deepEqual(
    result.map((r) => r.bytes),
    [197, 3866, 7632, 3963, 3963],
  );
  assert(result.every((r) => r.sigVerify && !r.replaceRecentBlockhash));
});

import { spawnSync } from "node:child_process";
test("faucet requires exact opt-in and requests once even on timeout", async () => {
  const child = spawnSync(process.execPath, ["replay/edgenet_faucet.mjs"], {
    encoding: "utf8",
  });
  assert.notEqual(child.status, 0);
  assert.match(child.stderr, /--request-test-sol/);
  let requests = 0,
    polls = 0;
  const call = async (method, params) => {
    if (method === "requestAirdrop") {
      requests++;
      assert.equal(params[1], 10000000);
      return { result: "1".repeat(88) };
    }
    assert.equal(method, "getBalance");
    polls++;
    return { result: { value: 0 } };
  };
  await assert.rejects(
    fund(
      new Uint8Array(32),
      async () => current.CURRENT_GENESIS,
      call,
      async () => {},
    ),
    /not confirmed/,
  );
  assert.equal(requests, 1);
  assert.equal(polls, 21);
});
test("historical replay options distinguish expiry from replaced lifetime", async () => {
  const read = async () => ({
    context: { slot: 123 },
    value: { err: "BlockhashNotFound" },
  });
  for (const replace of [false, true]) {
    const result = await simulate(read, [0], replace);
    assert.equal(result.sigVerify, !replace);
    assert.equal(result.replaceRecentBlockhash, replace);
    assert.equal(result.outcome, "BlockhashNotFound");
  }
});

import { readFileSync } from "node:fs";
import pda from "../node_modules/.cache/current-edgenet/lib/sdk/pda.js";
import { simulate as shapeReplay } from "../replay/edgenet_shapes.mjs";

const syntheticHash = "1".repeat(32);
const saved = JSON.parse(
  readFileSync(new URL("./fixtures/edgenet/wires.json", import.meta.url)),
);
const fixtures = Object.entries(saved)
  .slice(0, 3)
  .map(([id, raw]) => {
    const tx = sdk.deserializeTransactionV2(Buffer.from(raw, "base64"));
    const signature = pda.encodeBase58(
      sdk.serializeTypedSignature(tx.signatures[0]),
    );
    assert.equal(current.verifyCurrentWire(raw, signature).txid, id);
    return { id, raw, signature };
  });

// These saved V2 wires stand in for the current block. No network observations
// or synthetic receipts from this test are published as Edgenet evidence.
function fixtureRpc({
  duplicate = false,
  wrongControl = false,
  reset = false,
} = {}) {
  let genesisReads = 0;
  let simulations = 0;
  const call = async (method, params) => {
    switch (method) {
      case "getGenesisHash":
        return ++genesisReads > 1 && reset ? "reset" : current.CURRENT_GENESIS;
      case "getVersion":
        return { "solana-core": "fixture" };
      case "getSlot":
        return current.CURRENT_SLOT + 1;
      case "getLatestBlockhash":
        return { value: { blockhash: syntheticHash } };
      case "getBlock": {
        const [slot, { encoding }] = params;
        if (slot !== current.CURRENT_SLOT)
          return { blockhash: syntheticHash, transactions: [] };
        return {
          blockhash: current.CURRENT_BLOCKHASH,
          transactions: fixtures.map((item) => {
            const f = duplicate ? fixtures[0] : item;
            return {
              version: 2,
              meta: { err: null, computeUnitsConsumed: 7 },
              transaction:
                encoding === "base64"
                  ? [f.raw, encoding]
                  : { signatures: [f.signature] },
            };
          }),
        };
      }
      case "simulateTransaction": {
        simulations++;
        const [raw, opts] = params;
        assert.notEqual(opts.sigVerify, opts.replaceRecentBlockhash);
        const wire = Buffer.from(raw, "base64");
        if (wire.length > 8192) return { sizeRejected: true };
        const valid = sdk.verifyTransactionV2Signatures(
          sdk.deserializeTransactionV2(new Uint8Array(wire)),
        ).valid;
        return {
          context: { slot: 1 },
          value: {
            err: valid || wrongControl ? null : "SignatureFailure",
            unitsConsumed: 0,
          },
        };
      }
      default:
        assert.fail("unexpected RPC method");
    }
  };
  return { call, simulations: () => simulations };
}

test("complete offline replay distinguishes historical, sampled and simulated results", async () => {
  const rpc = fixtureRpc();
  const waits = [];
  const result = await runLab(rpc.call, 2, async (ms) => waits.push(ms));
  assert.deepEqual(waits, [30000]);
  assert.equal(result.blocks.length, 2);
  assert.deepEqual(
    result.reference.v2.map((r) => r.txid),
    fixtures.map((f) => f.id),
  );
  assert.equal(result.simulations.length, 12);
  assert.equal(rpc.simulations(), 18);
  assert(
    result.reference.v2.every(
      (r) =>
        r.finalizedExecution === "ok" &&
        r.originalLifetimeWithSignatureCheck.sigVerify &&
        !r.replacedLifetimeWithoutSignatureCheck.sigVerify,
    ),
  );
});
test("duplicate reference, missing signature control or cluster reset invalidates the run", async () => {
  const duplicate = fixtureRpc({ duplicate: true });
  await assert.rejects(runLab(duplicate.call), /duplicate reference/);
  assert.equal(duplicate.simulations(), 0);
  await assert.rejects(
    runLab(fixtureRpc({ wrongControl: true }).call),
    /signature control failed/,
  );
  await assert.rejects(runLab(fixtureRpc({ reset: true }).call), /reset/);
});
test("read client rejects malformed envelopes and does not expose RPC messages", async () => {
  for (const bad of [
    { error: null },
    { result: 1, error: { code: 1, message: "details" } },
    { id: 2, result: 1 },
    { error: { code: 123, message: "details" } },
  ]) {
    const call = client(
      [],
      async () => Response.json({ jsonrpc: "2.0", id: 1, ...bad }),
      async () => {},
    );
    await assert.rejects(
      call("getVersion"),
      (error) => !error.message.includes("details"),
    );
  }
  await assert.rejects(
    simulate(
      async () => ({ context: { slot: 2 }, value: { err: "simulated" } }),
      [0],
    ),
  );
  await assert.rejects(
    matrix(async () => ({ value: { blockhash: "1".repeat(33) } })),
    /noncanonical/,
  );
});
test("all saved application shapes build to their expected sizes without submission", async () => {
  const shapes = JSON.parse(
    readFileSync(new URL("../replay/edgenet-shapes.in.json", import.meta.url)),
  );
  assert.equal(shapes.length, 80);
  const payer = postQuantum(new Uint8Array(32).fill(1));
  for (const shape of shapes) {
    const result = await shapeReplay(shape, false, {
      payer,
      blockhash: syntheticHash,
      rpc: async (method, [wire, options]) => {
        assert.equal(method, "simulateTransaction");
        assert.equal(options.sigVerify, true);
        const bytes = Buffer.from(wire, "base64");
        assert.equal(bytes.length, shape.bytes);
        assert(
          sdk.verifyTransactionV2Signatures(
            sdk.deserializeTransactionV2(new Uint8Array(bytes)),
          ).valid,
        );
        return { result: { value: { err: null } } };
      },
    });
    assert.equal(result.simulation, "ok");
  }
});
