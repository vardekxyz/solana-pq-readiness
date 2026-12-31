import { decodeBase58, encodeBase58 } from "./base58";

export const TRANSACTION_ID_BYTES = 32;
export const INDEX_KEY_BYTES = 64;
export const INDEX_KEY_PADDING = 0xff;

function fromHex(value: string) {
  if (!/^[0-9a-f]{64}$/i.test(value))
    throw Error("Transaction ID must be exactly 64 hexadecimal characters");
  const bytes = new Uint8Array(TRANSACTION_ID_BYTES);
  for (let i = 0; i < bytes.length; i++)
    bytes[i] = Number.parseInt(value.slice(i * 2, i * 2 + 2), 16);
  return bytes;
}

export function transactionIdHex(bytes: Uint8Array) {
  if (bytes.length !== TRANSACTION_ID_BYTES)
    throw Error("Transaction ID must be 32 bytes");
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join(
    "",
  );
}

/**
 * Builds the 64-byte signature-shaped lookup key used by the pinned TxV2
 * prototype. The public transaction ID remains the first 32-byte hash as hex.
 */
export function transactionIndexKey(id: Uint8Array) {
  if (id.length !== TRANSACTION_ID_BYTES)
    throw Error("Transaction ID must be 32 bytes");
  const key = new Uint8Array(INDEX_KEY_BYTES).fill(INDEX_KEY_PADDING);
  key.set(id);
  return key;
}

export function transactionIdFromIndexKey(key: Uint8Array) {
  if (key.length !== INDEX_KEY_BYTES) return undefined;
  if (
    !key
      .subarray(TRANSACTION_ID_BYTES)
      .every((byte) => byte === INDEX_KEY_PADDING)
  )
    return undefined;
  return transactionIdHex(key.subarray(0, TRANSACTION_ID_BYTES));
}

export type ParsedTransactionLookup = {
  inputEncoding: "hex" | "base58";
  kind: "transactionId" | "signature";
  key: Uint8Array;
  display: string;
};

/**
 * Mirrors the pinned prototype's parser. A 64-character hexadecimal ID is
 * converted to the padded internal key. Any other input must decode as a
 * 64-byte signature-shaped key. The Base58 representation has variable width.
 */
export function parseTransactionLookup(value: string): ParsedTransactionLookup {
  if (/^[0-9a-f]{64}$/i.test(value)) {
    const key = transactionIndexKey(fromHex(value));
    return {
      inputEncoding: "hex",
      kind: "transactionId",
      key,
      display: transactionIdHex(key.subarray(0, 32)),
    };
  }
  const key = decodeBase58(value);
  if (key.length !== INDEX_KEY_BYTES)
    throw Error("Signature lookup key must decode to 64 bytes");
  const id = transactionIdFromIndexKey(key);
  return {
    inputEncoding: "base58",
    kind: id ? "transactionId" : "signature",
    key,
    display: id ?? encodeBase58(key),
  };
}
