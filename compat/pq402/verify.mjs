// The SDK receives only the wire. Decoder errors stay errors, even on a
// negative fixture. Only an explicit false counts as a rejected signature.
import { parseTransactionV2, verifyTypedSignature } from "@pq402xyz/sdk";

export async function verifyWire(wire) {
  const tx = parseTransactionV2(wire);
  let checked = 0;
  for (const [index, slot] of tx.signatures.entries()) {
    if (slot.scheme !== 1) continue;
    const valid = await verifyTypedSignature(tx, index);
    if (typeof valid !== "boolean") throw Error("Missing signature verdict");
    if (!valid) return false;
    checked++;
  }
  if (!checked) throw Error("No ML-DSA-44 signature");
  return true;
}
