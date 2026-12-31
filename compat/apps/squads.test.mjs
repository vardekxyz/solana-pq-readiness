import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  getCompiledTransactionMessageDecoder,
  getTransactionDecoder,
} from "@solana/kit";
import { replay, request, verifySource } from "./squads.mjs";

const wires = JSON.parse(
  readFileSync(new URL("../wires.json", import.meta.url)),
);

test("the pinned reader requests V1 and decodes each saved legacy through V1 wire", async () => {
  const outcomes = await replay(
    wires,
    getTransactionDecoder(),
    getCompiledTransactionMessageDecoder(),
  );
  assert.deepEqual(
    outcomes.map((o) => o.result),
    ["decoded", "decoded", "decoded", "failed", "failed", "failed", "failed"],
  );
  assert.ok(
    outcomes
      .slice(3)
      .every(
        (o) => !o.withinRequestedVersion && o.stage === "transaction_decoder",
      ),
  );
  assert.ok(outcomes.slice(0, 3).every((o) => o.withinRequestedVersion));
  assert.deepEqual(request, {
    encoding: "base64",
    maxSupportedTransactionVersion: 1,
    commitment: "confirmed",
  });
  assert.deepEqual(
    outcomes.slice(0, 3).map((o) => o.staticAccounts),
    [3, 7, 22],
  );
});

test("the source projection rejects a changed request or decoder path", () => {
  const source =
    "getTransaction(signature, { encoding: 'base64', maxSupportedTransactionVersion: 1, commitment: 'confirmed' })\ngetTransactionDecoder().decode(fromBase64(tx.transaction[0]))\ngetCompiledTransactionMessageDecoder().decode(messageBytes)\nconst keys = [...message.staticAccounts,";
  verifySource(source);
  assert.throws(() => verifySource(source.replace("Version: 1", "Version: 2")));
});

test("message and account shape failures stay separate from transaction decoding", () => {
  const first = wires.slice(0, 1);
  const decoder = { decode: () => ({ messageBytes: new Uint8Array() }) };
  for (const [stage, decode] of [
    [
      "message_decoder",
      () => {
        throw new Error("malformed");
      },
    ],
    ["message_version", () => ({ version: 0 })],
    ["static_accounts", () => ({ version: "legacy" })],
  ])
    assert.equal(replay(first, decoder, { decode })[0].stage, stage);
});

test("the published comparison preserves all seven wires and the V1 ceiling", () => {
  const evidence = JSON.parse(
    readFileSync(new URL("../../data/squads-reader.json", import.meta.url)),
  );
  assert.deepEqual(evidence.request, request);
  assert.deepEqual(
    evidence.variants.map((v) => v.id),
    ["locked", "experimental"],
  );
  for (const { id, outcomes } of evidence.variants) {
    assert.equal(outcomes.length, 7);
    for (const [i, row] of outcomes.entries()) {
      const fixture = wires[i];
      assert.equal(row.transaction, fixture.transaction);
      assert.equal(row.format, fixture.format);
      assert.equal(row.bytes, fixture.bytes);
      assert.equal(
        row.wireSha256,
        createHash("sha256")
          .update(Buffer.from(fixture.wire, "base64"))
          .digest("hex"),
      );
      assert.equal(row.withinRequestedVersion, i < 3);
      if (id === "locked" && i >= 3) {
        assert.equal(row.result, "failed");
        assert.equal(row.stage, "transaction_decoder");
      } else {
        assert.equal(row.result, "decoded");
        assert.equal(row.decodedVersion, ["legacy", 0, 1, 2, 2, 2, 2][i]);
        assert.equal(row.staticAccounts, [3, 7, 22, 3, 3, 4, 5][i]);
      }
    }
  }
});
