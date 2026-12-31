// Exercises @pq402xyz/sdk v2-only reader, ML-DSA-44 verification, and 8 KiB wire serialization.
import {
  computeTransactionId,
  parseTransactionV2,
  serializeTransactionV2,
  verifyTypedSignature,
} from "@pq402xyz/sdk";

import { check, checkSizes } from "../read.mjs";

const reader = {
  read: (bytes) => {
    const wire = new Uint8Array(bytes);
    const tx = parseTransactionV2(wire);
    computeTransactionId(wire);
    for (let i = 0; i < tx.signatures.length; i += 1) {
      if (tx.signatures[i].scheme === 1 && !verifyTypedSignature(tx, i)) {
        throw new Error(`ML-DSA-44 signature ${i} failed verification`);
      }
    }
    return tx;
  },
  write: (tx) => {
    const signatures = tx.signatures.map((slot) => {
      if (slot.scheme === 0) {
        return Buffer.concat([Buffer.from([0]), Buffer.from(slot.signature)]);
      }
      if (slot.scheme === 1) {
        return Buffer.concat([
          Buffer.from([1, slot.bump]),
          Buffer.from(slot.publicKey),
          Buffer.from(slot.signature),
        ]);
      }
      throw new Error(`Unsupported signature scheme ${slot.scheme}`);
    });
    return serializeTransactionV2(tx.message, signatures);
  },
  isV2: (tx) => tx.version === 0x82,
};

await check("pq402/pq402", "@pq402xyz/sdk", "0.11.1", reader);
await checkSizes("pq402/pq402", reader);
