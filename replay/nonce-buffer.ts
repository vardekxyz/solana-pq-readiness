/**
 * Synthetic TxV2 durable-nonce buffer shapes.
 *
 * These are byte-level reference messages. They are never submitted to an RPC
 * node and deliberately do not model nonce-account state or device memory.
 */
import { deepStrictEqual } from "node:assert";
import {
  buildV2Transaction,
  MlDsa44Signer,
  signV2Transaction,
} from "../lib/sdk/v2";
import {
  deserializeTransactionV2,
  serializeTransactionV2,
  verifyTransactionV2Signatures,
  type MessageV2,
} from "../lib/sdk/txv2";
import { decodeBase58 } from "../lib/sdk/base58";
import { SYSTEM_PROGRAM_ID_BYTES } from "../lib/sdk/constants";

export const SYNTHETIC_NONCE_INPUTS = {
  system: SYSTEM_PROGRAM_ID_BYTES,
  recentBlockhashesSysvar: decodeBase58(
    "SysvarRecentB1ockHashes11111111111111111111",
  ),
  nonceAccount: Uint8Array.from({ length: 32 }, (_, i) => i + 17),
  recipient: Uint8Array.from({ length: 32 }, (_, i) => (i * 7 + 11) & 255),
  recentHash: Uint8Array.from({ length: 32 }, (_, i) => (i * 5 + 1) & 255),
  durableNonce: Uint8Array.from({ length: 32 }, (_, i) => (i * 13 + 3) & 255),
  advanceNonceData: new Uint8Array([4, 0, 0, 0]),
  transferData: new Uint8Array([2, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0]),
};

// SystemInstruction::AdvanceNonceAccount is the little-endian u32 discriminant
// 4 in the legacy System Program instruction encoding. This experiment checks
// V2 wire buffers only. It does not assert validator execution semantics.
const {
  system: SYSTEM,
  recentBlockhashesSysvar: RECENT_BLOCKHASHES_SYSVAR,
  nonceAccount: NONCE_ACCOUNT,
  recipient: RECIPIENT,
  recentHash: RECENT_HASH,
  durableNonce: DURABLE_NONCE,
  advanceNonceData: ADVANCE_NONCE,
  transferData: TRANSFER,
} = SYNTHETIC_NONCE_INPUTS;

type Shape = {
  name: string;
  authority: "fee-payer" | "separate" | "none";
  messageBytes: number;
  wireBytes: number;
  signerSlots: number;
  staticKeys: number;
  instructions: number;
  advanceFirst: boolean;
  nonceWritable: boolean;
  signaturesVerified: boolean;
  roundTripBytes: number;
};

function indexOf(message: MessageV2, bytes: Uint8Array) {
  return message.accountKeys.findIndex(
    (key) => key.length === bytes.length && key.every((b, i) => b === bytes[i]),
  );
}

export function assertSyntheticNonceLayout(message: MessageV2) {
  const nonce = indexOf(message, NONCE_ACCOUNT);
  const system = indexOf(message, SYSTEM);
  const sysvar = indexOf(message, RECENT_BLOCKHASHES_SYSVAR);
  const first = message.instructions[0];
  if (
    !first ||
    first.programIdIndex !== system ||
    first.data.length !== ADVANCE_NONCE.length ||
    !first.data.every((byte, i) => byte === ADVANCE_NONCE[i])
  )
    throw Error("AdvanceNonceAccount must be the first System instruction");
  if (
    first.accountKeyIndexes[0] !== nonce ||
    first.accountKeyIndexes[1] !== sysvar
  )
    throw Error("Nonce instruction account order is invalid");
  const writableUnsigned =
    message.accountKeys.length -
    message.header.numRequiredSignatures -
    message.header.numReadonlyUnsignedAccounts;
  if (
    nonce < message.header.numRequiredSignatures ||
    nonce >= message.header.numRequiredSignatures + writableUnsigned
  )
    throw Error("Nonce account must be writable and unsigned");
}

async function shape(
  name: string,
  useNonce: boolean,
  separateAuthority: boolean,
): Promise<Shape & { wire: Uint8Array }> {
  const payer = MlDsa44Signer.generate();
  const authority = separateAuthority ? MlDsa44Signer.generate() : payer;
  const instructions = useNonce
    ? [
        {
          programId: SYSTEM,
          keys: [
            { pubkey: NONCE_ACCOUNT, isSigner: false, isWritable: true },
            {
              pubkey: RECENT_BLOCKHASHES_SYSVAR,
              isSigner: false,
              isWritable: false,
            },
            {
              pubkey: authority.addressBytes,
              isSigner: true,
              isWritable: false,
            },
          ],
          data: ADVANCE_NONCE,
        },
        {
          programId: SYSTEM,
          keys: [
            { pubkey: payer.addressBytes, isSigner: true, isWritable: true },
            { pubkey: RECIPIENT, isSigner: false, isWritable: true },
          ],
          data: TRANSFER,
        },
      ]
    : [
        {
          programId: SYSTEM,
          keys: [
            { pubkey: payer.addressBytes, isSigner: true, isWritable: true },
            { pubkey: RECIPIENT, isSigner: false, isWritable: true },
          ],
          data: TRANSFER,
        },
      ];
  const built = buildV2Transaction({
    feePayer: payer.addressBytes,
    lifetimeSpecifier: useNonce ? DURABLE_NONCE : RECENT_HASH,
    instructions,
  });
  if (useNonce) assertSyntheticNonceLayout(built.message);
  const signed = await signV2Transaction(
    built.message,
    separateAuthority ? [payer, authority] : [payer],
  );
  const decoded = deserializeTransactionV2(signed.wireBytes);
  deepStrictEqual(serializeTransactionV2(decoded), signed.wireBytes);
  const verified = verifyTransactionV2Signatures(decoded).valid;
  if (!verified) throw Error("Synthetic ML-DSA-44 signature did not verify");
  return {
    name,
    wire: signed.wireBytes,
    authority: useNonce
      ? separateAuthority
        ? "separate"
        : "fee-payer"
      : "none",
    messageBytes: built.serializedMessage.length,
    wireBytes: signed.wireBytes.length,
    signerSlots: signed.wireBytes.length - built.serializedMessage.length,
    staticKeys: built.message.accountKeys.length,
    instructions: built.message.instructions.length,
    advanceFirst: useNonce,
    nonceWritable: useNonce,
    signaturesVerified: verified,
    roundTripBytes: serializeTransactionV2(decoded).length,
  };
}

export function nonceFixtures() {
  return Promise.all([
    shape("recent-hash / one ML-DSA-44 signer", false, false),
    shape("durable-nonce / fee payer is authority", true, false),
    shape("durable-nonce / separate ML-DSA-44 authority", true, true),
  ]);
}

export async function nonceBufferReport() {
  const shapes = (await nonceFixtures()).map(({ wire, ...shape }) => shape);
  return {
    schemaVersion: 1,
    source: "SolPQ offline TxV2 reference implementation",
    kind: "synthetic_durable_nonce_wire_buffer",
    scope:
      "Synthetic byte-exact TxV2 messages signed with ephemeral in-memory ML-DSA-44 keys. No RPC, validator, nonce account or hardware device was used.",
    documentation:
      "https://solana.com/developers/guides/advanced/introduction-to-durable-nonces",
    method:
      "Durable-nonce variants put a synthetic AdvanceNonceAccount System instruction first, use a 32-byte durable-nonce lifetime value, then serialize, sign, deserialize, reserialize and verify typed signatures.",
    limitations:
      "Byte counts describe serialized message and signed wire buffers only. They do not establish durable-nonce execution, hardware-wallet RAM, clear-signing support, account state, fees or validator acceptance.",
    shapes,
  };
}
