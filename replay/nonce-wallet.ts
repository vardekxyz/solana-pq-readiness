/**
 * Deterministic Wallet Standard signing paths for a durable-nonce TxV2
 * message. This stays offline so it can only establish adapter behavior.
 */
import { deepStrictEqual, strict as assert } from "node:assert";
import {
  ReferencePqWallet,
  type PqWalletAccount,
  SolanaSignTypedTransaction,
  StandardConnect,
  SYSTEM_PROGRAM_ID_BYTES,
} from "../lib/sdk/wallet";
import {
  bytesToHex,
  deserializeTransactionV2,
  serializeMessageV2,
  serializeTransactionV2,
  type TypedSignatureEntry,
  verifyTransactionV2Signatures,
} from "../lib/sdk/txv2";
import {
  ML_DSA_44_SIGNATURE_BYTES,
  SIGNATURE_SCHEME_ED25519,
  ED25519_SIGNATURE_BYTES,
  ED25519_TYPED_SLOT_BYTES,
  ML_DSA_44_TYPED_SLOT_BYTES,
  SIGNATURE_SCHEME_ML_DSA_44,
} from "../lib/sdk/constants";
import { buildV2Transaction } from "../lib/sdk/v2";
import {
  assertSyntheticNonceLayout,
  SYNTHETIC_NONCE_INPUTS,
} from "./nonce-buffer";

export type WalletNonceFixture = {
  readonly transaction: "wallet durable nonce / fee payer authority";
  readonly wire: Uint8Array;
  readonly bytes: number;
  readonly walletTxidHex: string;
  readonly signaturesVerified: true;
};

export type WalletNonceCoSigningFixture = {
  readonly transaction: "wallet durable nonce / two ML-DSA-44 cosigners";
  readonly wire: Uint8Array;
  readonly bytes: number;
  readonly walletTxidHex: string;
  readonly signaturesVerified: true;
  readonly firstSignaturePreserved: true;
};

function nonceTransfer(payer: string, authority: string) {
  return buildV2Transaction({
    feePayer: payer,
    lifetimeSpecifier: SYNTHETIC_NONCE_INPUTS.durableNonce,
    instructions: [
      {
        programId: SYSTEM_PROGRAM_ID_BYTES,
        keys: [
          {
            pubkey: SYNTHETIC_NONCE_INPUTS.nonceAccount,
            isSigner: false,
            isWritable: true,
          },
          {
            pubkey: SYNTHETIC_NONCE_INPUTS.recentBlockhashesSysvar,
            isSigner: false,
            isWritable: false,
          },
          { pubkey: authority, isSigner: true, isWritable: false },
        ],
        data: SYNTHETIC_NONCE_INPUTS.advanceNonceData,
      },
      {
        programId: SYSTEM_PROGRAM_ID_BYTES,
        keys: [
          { pubkey: payer, isSigner: true, isWritable: true },
          {
            pubkey: SYNTHETIC_NONCE_INPUTS.recipient,
            isSigner: false,
            isWritable: true,
          },
        ],
        data: SYNTHETIC_NONCE_INPUTS.transferData,
      },
    ],
  });
}

function placeholder(account: PqWalletAccount): TypedSignatureEntry {
  if (account.schemeId === SIGNATURE_SCHEME_ED25519)
    return {
      scheme: account.schemeId,
      bump: 0,
      publicKey: new Uint8Array(0),
      signature: new Uint8Array(ED25519_SIGNATURE_BYTES),
    };
  return {
    scheme: SIGNATURE_SCHEME_ML_DSA_44,
    bump: account.bump,
    publicKey: new Uint8Array(account.publicKey),
    signature: new Uint8Array(ML_DSA_44_SIGNATURE_BYTES),
  };
}

/**
 * Signs exactly one synthetic durable-nonce message using an in-memory,
 * deterministic ReferencePqWallet account. No account, RPC, or validator is
 * contacted, and callers should not persist the returned wire.
 */
export async function walletNonceFixture(): Promise<WalletNonceFixture> {
  const wallet = ReferencePqWallet.create({
    includeEd25519: false,
    mlDsa44Seed: new Uint8Array(32).fill(11),
  });
  const { accounts } = await wallet.features[StandardConnect].connect();
  assert.equal(accounts.length, 1, "wallet account count");
  const account = accounts[0]!;
  const built = nonceTransfer(account.address, account.address);
  assertSyntheticNonceLayout(built.message);
  const [signed] = await wallet.features[
    SolanaSignTypedTransaction
  ].signTypedTransaction({
    transaction: built.serializedMessage,
    account,
    chain: "solana:edgenet",
  });
  assert(signed, "wallet signed transaction");
  assert.equal(bytesToHex(signed.txid), built.txidHex, "wallet transaction ID");
  const decoded = deserializeTransactionV2(signed.signedTransaction);
  deepStrictEqual(serializeMessageV2(decoded.message), built.serializedMessage);
  deepStrictEqual(serializeTransactionV2(decoded), signed.signedTransaction);
  assert(
    verifyTransactionV2Signatures(decoded).valid,
    "wallet typed signature",
  );
  return {
    transaction: "wallet durable nonce / fee payer authority",
    wire: signed.signedTransaction,
    bytes: signed.signedTransaction.length,
    walletTxidHex: built.txidHex,
    signaturesVerified: true,
  };
}

/**
 * Uses two deterministic in-memory Wallet Standard accounts to fill a partial
 * durable-nonce TxV2 wire in sequence. It never contacts an RPC or validator.
 */
export async function walletNonceCoSigningFixture(): Promise<WalletNonceCoSigningFixture> {
  return {
    transaction: "wallet durable nonce / two ML-DSA-44 cosigners",
    ...(await signPair("ml-dsa-44", "ml-dsa-44", "payer")),
  };
}

type Scheme = PqWalletAccount["signatureType"];
type Role = "payer" | "authority";

async function signer(scheme: Scheme, seed: number) {
  const wallet = ReferencePqWallet.create({
    includeEd25519: scheme === "ed25519",
    mlDsa44Seed: new Uint8Array(32).fill(seed),
    ed25519Seed: new Uint8Array(32).fill(seed + 16),
  });
  const { accounts } = await wallet.features[StandardConnect].connect();
  const account = accounts.find((a) => a.signatureType === scheme);
  assert(account, "requested reference account");
  return {
    account,
    sign: (transaction: Uint8Array) =>
      wallet.features[SolanaSignTypedTransaction].signTypedTransaction({
        transaction,
        account,
        chain: "solana:edgenet",
      }),
  };
}

async function signPair(
  payerScheme: Scheme,
  authorityScheme: Scheme,
  first: Role,
) {
  const payer = await signer(payerScheme, 12);
  const authority = await signer(authorityScheme, 13);
  const built = nonceTransfer(payer.account.address, authority.account.address);
  assertSyntheticNonceLayout(built.message);
  assert.equal(built.message.header.numRequiredSignatures, 2);
  assert.equal(
    built.message.instructions[0]!.accountKeyIndexes[2],
    1,
    "distinct nonce authority",
  );
  const accounts = [payer.account, authority.account];
  const placeholders = accounts.map(placeholder);
  const partial = serializeTransactionV2({
    message: built.message,
    signatures: placeholders,
  });
  const firstIndex = first === "payer" ? 0 : 1;
  const [start, end] =
    first === "payer" ? [payer, authority] : [authority, payer];
  const [signed] = await start.sign(partial);
  assert(signed);
  const intermediate = deserializeTransactionV2(signed.signedTransaction);
  const check = verifyTransactionV2Signatures(intermediate);
  assert.equal(check.valid, false);
  deepStrictEqual(
    check.results.map((r) => r.valid),
    [firstIndex === 0, firstIndex === 1],
  );
  deepStrictEqual(
    intermediate.signatures[1 - firstIndex],
    placeholders[1 - firstIndex],
  );
  deepStrictEqual(
    serializeMessageV2(intermediate.message),
    built.serializedMessage,
  );
  assert.equal(bytesToHex(signed.txid), built.txidHex);
  const [complete] = await end.sign(signed.signedTransaction);
  assert(complete);
  assert.equal(bytesToHex(complete.txid), built.txidHex);
  const decoded = deserializeTransactionV2(complete.signedTransaction);
  deepStrictEqual(
    decoded.signatures[firstIndex],
    intermediate.signatures[firstIndex],
  );
  deepStrictEqual(
    decoded.signatures.map((s) => s.scheme),
    accounts.map((a) => a.schemeId),
  );
  deepStrictEqual(serializeMessageV2(decoded.message), built.serializedMessage);
  deepStrictEqual(serializeTransactionV2(decoded), complete.signedTransaction);
  assert(
    verifyTransactionV2Signatures(decoded).valid,
    "cosigned typed signatures",
  );
  const expected = accounts.reduce(
    (bytes, a) =>
      bytes +
      (a.schemeId === SIGNATURE_SCHEME_ED25519
        ? ED25519_TYPED_SLOT_BYTES
        : ML_DSA_44_TYPED_SLOT_BYTES),
    built.serializedMessage.length,
  );
  assert.equal(complete.signedTransaction.length, expected);
  return {
    wire: complete.signedTransaction,
    bytes: expected,
    walletTxidHex: built.txidHex,
    signaturesVerified: true as const,
    firstSignaturePreserved: true as const,
  };
}

export async function mixedNonceFixtures() {
  const rows = [];
  for (const payer of ["ml-dsa-44", "ed25519"] as const) {
    const authority = payer === "ed25519" ? "ml-dsa-44" : "ed25519";
    let expectedId: string | undefined;
    for (const first of ["payer", "authority"] as const) {
      const fixture = await signPair(payer, authority, first);
      if (expectedId !== undefined)
        assert.equal(
          fixture.walletTxidHex,
          expectedId,
          "signing order changed the ID",
        );
      expectedId = fixture.walletTxidHex;
      rows.push({
        transaction: "mixed nonce / " + payer + " payer / " + first + " first",
        payer,
        authority,
        first,
        ...fixture,
      });
    }
  }
  return rows;
}
