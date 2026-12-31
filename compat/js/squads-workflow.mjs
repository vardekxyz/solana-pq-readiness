// Independent offline cross-check. Synthetic addresses and empty signature slots.
import assert from "node:assert/strict";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const sq = require("@sqds/multisig");
const { PublicKey, TransactionMessage } = require("web3js-v1");
const { createTransferCheckedInstruction } = require("@solana/spl-token");
const {
  serializeMessageV2,
  serializeTransactionV2,
} = require("../../node_modules/.cache/nonce-reader/lib/sdk/txv2.js");
const study = require("../../public/squads-workflow.json");
const key = (n) => new PublicKey(Buffer.alloc(32, n));
const people = { A: key(1), B: key(2), C: key(3), sponsor: key(4) };
const [multisigPda] = sq.getMultisigPda({ createKey: key(5) });
const common = { multisigPda, transactionIndex: 1n };
const [vault] = sq.getVaultPda({ multisigPda, index: 0 });
const transfer = (owner, signers) =>
  createTransferCheckedInstruction(
    key(6),
    key(7),
    key(8),
    owner,
    1000000n,
    6,
    signers.map((publicKey) => ({ publicKey })),
  );
const message = (payerKey, instructions) =>
  new TransactionMessage({
    payerKey,
    recentBlockhash: key(9).toBase58(),
    instructions,
  });
const inner = message(vault, [transfer(vault, [])]);
const create = sq.instructions.vaultTransactionCreate({
  ...common,
  creator: people.A,
  vaultIndex: 0,
  ephemeralSigners: 0,
  transactionMessage: inner,
});
const proposal = sq.instructions.proposalCreate({
  ...common,
  creator: people.A,
});
const compiled = inner.compileToV0Message();
const [stored] = sq.types.transactionMessageBeet.deserialize(
  create.data.subarray(14),
);
assert.deepEqual(
  stored.accountKeys.map((k) => k.toBase58()),
  compiled.staticAccountKeys.map((k) => k.toBase58()),
);
const remaining = compiled.staticAccountKeys.map((pubkey, i) => ({
  pubkey,
  isWritable: compiled.isAccountWritable(i),
  isSigner: false,
}));
let count = 0;
for (const row of study.rows) {
  const voters = [people.A, people.B, people.C].slice(0, row.threshold);
  const votes = voters.map((member) =>
    sq.instructions.proposalApprove({ ...common, member }),
  );
  const execute = sq.generated.createVaultTransactionExecuteInstruction({
    multisig: multisigPda,
    transaction: sq.getTransactionPda({ multisigPda, index: 1n })[0],
    proposal: sq.getProposalPda({ multisigPda, transactionIndex: 1n })[0],
    member: voters.at(-1),
    anchorRemainingAccounts: remaining,
  });
  const all = [create, proposal, ...votes, execute];
  const txs =
    row.route === "direct"
      ? [[transfer(key(10), voters)]]
      : row.route === "split"
        ? all.map((ix) => [ix])
        : row.route === "pair"
          ? row.threshold === 2
            ? [all]
            : [all.slice(0, 3), all.slice(3)]
          : [
              [create, proposal, votes[0]],
              ...votes.slice(1, -1).map((ix) => [ix]),
              [votes.at(-1), execute],
            ];
  assert.equal(txs.length, row.steps.length);
  txs.forEach((ixs, i) => {
    const step = row.steps[i];
    const payer =
      row.payer === "member"
        ? ixs[0].keys.find((k) => k.isSigner).pubkey
        : people.sponsor;
    const m = message(payer, ixs).compileToV0Message();
    const actual = m.staticAccountKeys.slice(0, m.header.numRequiredSignatures);
    assert.deepEqual(
      actual.map((k) => k.toBase58()),
      step.signers.map((s) => people[s].toBase58()),
    );
    const msg = {
      header: m.header,
      accountKeys: m.staticAccountKeys.map((k) => k.toBytes()),
      instructions: m.compiledInstructions,
      config: {},
      lifetimeSpecifier: key(9).toBytes(),
    };
    assert.equal(serializeMessageV2(msg).length, step.message);
    const signatures = actual.map((k) =>
      k.equals(people.sponsor) && row.payer === "ed25519"
        ? { scheme: 0, signature: Buffer.alloc(64) }
        : {
            scheme: 1,
            bump: 0,
            publicKey: Buffer.alloc(1312),
            signature: Buffer.alloc(2420),
          },
    );
    const tx = { message: msg, signatures };
    assert.equal(
      serializeTransactionV2(tx, { allowOversize: true }).length,
      step.bytes,
    );
    if (step.bytes > 8192)
      assert.throws(() => serializeTransactionV2(tx), /exceeds SIMD-0742/);
    else assert.equal(serializeTransactionV2(tx).length, step.bytes);
    count++;
  });
}
console.log(
  `${count} unsigned shapes checked across ${study.rows.length} cases`,
);
