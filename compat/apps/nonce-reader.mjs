import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { nonceFixtures } from "../../node_modules/.cache/nonce-reader/replay/nonce-buffer.js";
import {
  walletNonceFixture,
  mixedNonceFixtures,
  walletNonceCoSigningFixture,
} from "../../node_modules/.cache/nonce-reader/replay/nonce-wallet.js";
import { parseArgs } from "node:util";
import { experimentalReader, sourceFiles, repo, commit } from "./lifi.mjs";

const { values } = parseArgs({
  options: { check: { type: "boolean" }, "source-dir": { type: "string" } },
});
await sourceFiles(values["source-dir"]);
const fixtures = await nonceFixtures();
const { version, outcomes } = await experimentalReader(
  fixtures.map(({ name, wire, wireBytes }) => ({
    transaction: name,
    format: "v2",
    bytes: wireBytes,
    wire: Buffer.from(wire).toString("base64"),
  })),
);
const shapes = outcomes.map((row, i) => {
  const { authority } = fixtures[i];
  assert.equal(row.lifetime, authority === "none" ? "blockhash" : "nonce");
  assert.equal(row.wireRoundTrip, true);
  assert.equal(row.lookupKey.hexadecimal64, true);
  assert.equal(row.advertisedByAdapter, false);
  return {
    authority,
    bytes: row.bytes,
    lifetime: row.lifetime,
    wireRoundTrip: row.wireRoundTrip,
    hexadecimal64: row.lookupKey.hexadecimal64,
  };
});
async function checkWallet(walletFixture) {
  assert.match(walletFixture.walletTxidHex, /^[0-9a-f]{64}$/);
  const walletReader = await experimentalReader([
    {
      ...walletFixture,
      format: "v2",
      wire: Buffer.from(walletFixture.wire).toString("base64"),
    },
  ]);
  const [walletOutcome] = walletReader.outcomes;
  assert(walletOutcome, "wallet reader result");
  assert.equal(walletOutcome.lifetime, "nonce");
  assert.equal(walletOutcome.wireRoundTrip, true);
  assert.equal(walletOutcome.lookupKey.hexadecimal64, true);
  assert.equal(walletOutcome.lookupKey.length, 64);
  assert.equal(walletOutcome.result, "decoded");
  assert.equal(walletOutcome.format, "v2");
  assert.equal(walletOutcome.advertisedByAdapter, false);
  return {
    bytes: walletFixture.bytes,
    lookupIdMatches: true,
    lifetime: walletOutcome.lifetime,
    wireRoundTrip: walletOutcome.wireRoundTrip,
    hexadecimal64: walletOutcome.lookupKey.hexadecimal64,
    signaturesVerified: walletFixture.signaturesVerified,
  };
}
const pair = await walletNonceCoSigningFixture();
const mixed = [];
for (const fixture of await mixedNonceFixtures()) {
  const { payer, authority, first, firstSignaturePreserved } = fixture;
  mixed.push({
    payer,
    authority,
    first,
    ...(await checkWallet(fixture)),
    firstSignaturePreserved,
    partialVerified: false,
  });
}
const report = {
  mixed,
  schemaVersion: 1,
  repo,
  commit,
  sdk: "@solana/kit",
  version,
  scope:
    "Selected Kit calls from the pinned LI.FI reader on synthetic TxV2 messages, including single and sequential signing through SolPQ’s in-memory reference wallets. No validator, nonce account or RPC was used.",
  shapes,
  wallet: await checkWallet(await walletNonceFixture()),
  coSigning: {
    ...(await checkWallet(pair)),
    firstSignaturePreserved: pair.firstSignaturePreserved,
    partialVerified: false,
  },
};
if (values.check) {
  const saved = new URL("../../public/nonce-reader.json", import.meta.url);
  assert.deepEqual(report, JSON.parse(readFileSync(saved, "utf8")));
}
console.log(JSON.stringify(report, null, 2));
