import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { replay, verifySource } from "./snap.mjs";

const wires = JSON.parse(
  readFileSync(new URL("../wires.json", import.meta.url)),
);

test("the pinned wallet normalizer accepts only legacy and V0 messages", () => {
  const kit = {
    getBase64Encoder: () => ({ encode: (wire) => Buffer.from(wire, "base64") }),
    getTransactionDecoder: () => ({
      decode: () => ({ messageBytes: new Uint8Array() }),
    }),
    getCompiledTransactionMessageDecoder: () => ({
      decode: () => ({
        version: "legacy",
        staticAccounts: ["program"],
        instructions: [{ programAddressIndex: 0 }],
      }),
    }),
  };
  const outcomes = replay(wires.slice(0, 1), kit);
  assert.equal(outcomes[0].result, "passed_prefix");
  assert.equal(
    outcomes[0].wireSha256,
    createHash("sha256")
      .update(Buffer.from(wires[0].wire, "base64"))
      .digest("hex"),
  );
  const v1 = replay(
    wires.filter((w) => w.format === "v1"),
    {
      ...kit,
      getCompiledTransactionMessageDecoder: () => ({
        decode: () => ({ version: 1, staticAccounts: [], instructions: [] }),
      }),
    },
  );
  assert.equal(v1[0].stage, "wallet_version_gate");
});

test("the projection records decoder and program index stops separately", () => {
  const broken = {
    getBase64Encoder: () => ({ encode: (wire) => Buffer.from(wire, "base64") }),
    getTransactionDecoder: () => ({
      decode: () => {
        throw Error();
      },
    }),
    getCompiledTransactionMessageDecoder: () => ({ decode: () => ({}) }),
  };
  assert.equal(
    replay(wires.slice(0, 1), broken)[0].stage,
    "transaction_decoder",
  );
  const message = {
    getBase64Encoder: () => ({ encode: (wire) => Buffer.from(wire, "base64") }),
    getTransactionDecoder: () => ({
      decode: () => ({ messageBytes: new Uint8Array() }),
    }),
    getCompiledTransactionMessageDecoder: () => ({
      decode: () => {
        throw Error();
      },
    }),
  };
  assert.equal(replay(wires.slice(0, 1), message)[0].stage, "message_decoder");
  const index = {
    getBase64Encoder: () => ({ encode: (wire) => Buffer.from(wire, "base64") }),
    getTransactionDecoder: () => ({
      decode: () => ({ messageBytes: new Uint8Array() }),
    }),
    getCompiledTransactionMessageDecoder: () => ({
      decode: () => ({
        version: 0,
        staticAccounts: [],
        instructions: [{ programAddressIndex: 0 }],
      }),
    }),
  };
  assert.equal(
    replay(
      wires.filter((w) => w.format === "v0"),
      index,
    )[0].stage,
    "program_address_index",
  );
});

test("the source projection rejects changed version support", () => {
  const source =
    "compiledTransactionMessage.version === 'legacy'\ncompiledTransactionMessage.version === 0\nVersion 1 transaction messages are not supported\ncompiledTransactionMessage.staticAccounts[item.programAddressIndex]";
  verifySource("message", source);
  assert.throws(() =>
    verifySource("message", source.replace("=== 0", "=== 1")),
  );
});

test("the observed version gate stops V1 on both builds and all V2 after the SDK change", () => {
  const snapshot = JSON.parse(
    readFileSync(new URL("../../data/snap-reader.json", import.meta.url)),
  );
  assert.deepEqual(
    snapshot.variants.map((v) => v.id),
    ["locked", "experimental"],
  );
  for (const variant of snapshot.variants) {
    assert.equal(variant.outcomes.length, wires.length);
    for (const wire of wires) {
      const o = variant.outcomes.find(
        (o) => o.transaction === wire.transaction,
      );
      assert.equal(o.format, wire.format);
      assert.equal(o.bytes, wire.bytes);
      if (wire.format === "legacy" || wire.format === "v0")
        assert.equal(o.result, "passed_prefix");
      else if (wire.format === "v2" && variant.id === "locked")
        assert.equal(o.stage, "transaction_decoder");
      else {
        assert.equal(o.stage, "wallet_version_gate");
        assert.equal(o.decodedVersion, Number(wire.format.slice(1)));
      }
    }
  }
});
