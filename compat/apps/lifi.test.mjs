import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { replay, verifySource } from "./lifi.mjs";

const wires = JSON.parse(
  readFileSync(new URL("../wires.json", import.meta.url)),
);

const codecKit = (message) => ({
  getTransactionCodec: () => ({
    decode: () => ({ messageBytes: new Uint8Array() }),
  }),
  assertIsTransactionWithinSizeLimit: () => {},
  getCompiledTransactionMessageDecoder: () => ({ decode: () => message }),
  getBase64EncodedWireTransaction: () => wires[0].wire,
  getSignatureFromTransaction: () => "a".repeat(64),
  getTransactionLifetimeConstraintFromCompiledTransactionMessage: async () => ({
    blockhash: "blockhash",
  }),
});

test("the projection records decoder, size, message and stored-wire stops", async () => {
  const message = { version: "legacy", staticAccounts: ["program"] };
  const passed = await replay(wires.slice(0, 1), codecKit(message));
  assert.equal(passed[0].result, "decoded");
  assert.equal(
    passed[0].wireSha256,
    createHash("sha256")
      .update(Buffer.from(wires[0].wire, "base64"))
      .digest("hex"),
  );
  assert.deepEqual(passed[0].lookupKey, { length: 64, hexadecimal64: true });
  assert.equal(passed[0].lifetime, "blockhash");

  const badCodec = codecKit(message);
  badCodec.getTransactionCodec = () => ({
    decode: () => {
      throw Error();
    },
  });
  assert.equal(
    (await replay(wires.slice(0, 1), badCodec))[0].stage,
    "transaction_decoder",
  );
  const badSize = codecKit(message);
  badSize.assertIsTransactionWithinSizeLimit = () => {
    throw Error();
  };
  assert.equal(
    (await replay(wires.slice(0, 1), badSize))[0].stage,
    "size_limit",
  );
  const badMessage = codecKit(message);
  badMessage.getCompiledTransactionMessageDecoder = () => ({
    decode: () => {
      throw Error();
    },
  });
  assert.equal(
    (await replay(wires.slice(0, 1), badMessage))[0].stage,
    "message_decoder",
  );
  const badStored = codecKit(message);
  badStored.getSignatureFromTransaction = () => {
    throw Error();
  };
  assert.equal(
    (await replay(wires.slice(0, 1), badStored))[0].stage,
    "lookup_key",
  );
});

test("the advertised wallet-standard versions are separate from direct decoding", async () => {
  const v1 = await replay(
    wires.filter((wire) => wire.format === "v1"),
    codecKit({ version: 1, staticAccounts: [] }),
  );
  assert.equal(v1[0].result, "decoded");
  assert.equal(v1[0].advertisedByAdapter, false);
});

test("the source projection rejects changed wallet, storage and confirmation contracts", () => {
  const source = {
    adapter:
      "supportedTransactionVersions: ['legacy', 0] as const\ngetTransactionCodec().decode(input.transaction)\nassertIsTransactionWithinSizeLimit(transaction)\ngetBase64EncodedWireTransaction({",
    stored: "getTransactionCodec()\ngetSignatureFromTransaction(transaction)",
    lifetime:
      "getCompiledTransactionMessageDecoder()\ngetTransactionLifetimeConstraintFromCompiledTransactionMessage(\nreturn { kind: 'unknown' }",
    send: "getBase64EncodedWireTransaction(signedTransaction)\ngetSignatureFromTransaction(signedTransaction)\nencoding: 'base64' as const",
    confirm: "getSignatureStatuses([signature])",
  };
  for (const [name, text] of Object.entries(source)) verifySource(name, text);
  assert.throws(() =>
    verifySource(
      "adapter",
      source.adapter.replace("['legacy', 0]", "['legacy', 1]"),
    ),
  );
});

test("the saved comparison separates adapter metadata from V2 codec results", () => {
  const { variants } = JSON.parse(
    readFileSync(new URL("../../data/lifi-reader.json", import.meta.url)),
  );
  for (const { outcomes } of variants) {
    assert.deepEqual(
      outcomes.map((row) => row.format),
      wires.map((w) => w.format),
    );
    for (const row of outcomes) {
      assert.equal(
        row.advertisedByAdapter,
        ["legacy", "v0"].includes(row.format),
      );
      if (row.format !== "v2") assert.equal(row.wireRoundTrip, true);
    }
  }
  const v2 = (variant) => variant.outcomes.filter((row) => row.format === "v2");
  assert.equal(v2(variants[0]).length, 4);
  for (const row of v2(variants[0]))
    assert.equal(row.stage, "transaction_decoder");
  for (const row of v2(variants[1])) {
    assert.equal(row.wireRoundTrip, true);
    assert.equal(row.lifetime, "blockhash");
    assert.equal(row.lookupKey.hexadecimal64, true);
  }
});

test("a well-formed Kit lookup ID must equal the wallet transaction ID", async () => {
  const kit = codecKit({ version: "legacy", staticAccounts: ["program"] });
  await assert.rejects(
    replay([{ ...wires[0], walletTxidHex: "b".repeat(64) }], kit),
    /Kit lookup ID matches wallet transaction ID/,
  );
});
