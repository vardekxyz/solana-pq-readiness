import { CAP_8K, CAP_12K } from "./scenarios.ts";

// Compare one observed non-vote mix against a hypothetical 100M CU / 200 ms
// slot. computeUnitsConsumed is only an execution proxy: no scheduler costs,
// votes, account contention, extra verification cost or timing is inferred.
// replay/capacity.py uses a 5 MiB Agave entry budget, 48 B header + 8 B
// count per transaction and 963 B payload per data shred. Pool bytes within
// the slot, ignoring ticks, real entry boundaries, parity and FEC tail waste.
export const PACKING_MODEL = {
  cuLimit: 100_000_000,
  slotMs: 200,
  byteLimit: 5 * 2 ** 20,
  entryBytes: 56,
  shredPayloadBytes: 963,
} as const;

export interface PackingRow {
  originalBytes: number;
  pqBytes: number | null;
  cu: number | null;
  signature: string;
}

export interface PackingScenario {
  adoption: number;
  adopted: number;
  unencodable: number;
  over8192: number;
  over12288: number;
  missingCu: number;
  observedCu: number;
  originalBytes: number;
  modeledBytes: number;
  originalShreds: number;
  modeledShreds: number;
  packed8: number;
  packed12: number;
  packedBytes8: number;
  packedBytes12: number;
  packedCu8: number;
  packedCu12: number;
  cuLimited8: number;
  cuLimited12: number;
  byteLimited8: number;
  byteLimited12: number;
}

// FNV-1a on base58 signatures gives nested, repeatable samples across runs.
// The target is a share of transactions; realized counts vary by slot.
function bucket(signature: string): number {
  let hash = 2166136261;
  for (let i = 0; i < signature.length; i++) {
    hash = Math.imul(hash ^ signature.charCodeAt(i), 16777619);
  }
  return (hash >>> 0) % 100;
}

function packer() {
  let count = 0,
    bytes = 0,
    cu = 0,
    byteLimited = 0,
    cuLimited = 0;
  return {
    // Preserve observed order, skipping rows that no longer fit. Attribute
    // simultaneous failures to CU first so drops are mutually exclusive.
    offer(size: number, consumed: number) {
      if (cu + consumed > PACKING_MODEL.cuLimit) cuLimited++;
      else if (bytes + size > PACKING_MODEL.byteLimit) byteLimited++;
      else {
        count++;
        bytes += size;
        cu += consumed;
      }
    },
    result: () => ({ count, bytes, cu, byteLimited, cuLimited }),
  };
}

export function packSlot(rows: readonly PackingRow[]): PackingScenario[] {
  let missingCu = 0,
    observedCu = 0;
  const buckets = rows.map(({ originalBytes, pqBytes, cu, signature }) => {
    if (
      !signature ||
      !Number.isSafeInteger(originalBytes) ||
      originalBytes <= 0 ||
      (pqBytes !== null && (!Number.isSafeInteger(pqBytes) || pqBytes <= 0)) ||
      (cu !== null && (!Number.isSafeInteger(cu) || cu < 0))
    )
      throw new Error("Invalid packing row");
    if (cu === null) missingCu++;
    else observedCu += cu;
    return bucket(signature);
  });
  return [10, 25, 50, 100].map((adoption) => {
    const small = packer(),
      large = packer();
    let adopted = 0,
      unencodable = 0,
      over8192 = 0,
      over12288 = 0;
    let originalBytes = 0,
      modeledBytes = 0;
    for (const [index, row] of rows.entries()) {
      const pq = buckets[index] < adoption;
      if (pq) adopted++;
      const wire = pq ? row.pqBytes : row.originalBytes;
      if (wire === null) {
        unencodable++;
        continue;
      }
      // Paired pre-cap byte totals include failed transactions, oversize
      // transactions, and rows without execution telemetry in both arms.
      const size = wire + PACKING_MODEL.entryBytes;
      originalBytes += row.originalBytes + PACKING_MODEL.entryBytes;
      modeledBytes += size;
      if (wire > CAP_8K) over8192++;
      else if (row.cu !== null) small.offer(size, row.cu);
      if (wire > CAP_12K) over12288++;
      else if (row.cu !== null) large.offer(size, row.cu);
    }
    const a = small.result(),
      b = large.result();
    return {
      adoption,
      adopted,
      unencodable,
      over8192,
      over12288,
      missingCu,
      observedCu,
      originalBytes,
      modeledBytes,
      originalShreds: Math.ceil(
        originalBytes / PACKING_MODEL.shredPayloadBytes,
      ),
      modeledShreds: Math.ceil(modeledBytes / PACKING_MODEL.shredPayloadBytes),
      packed8: a.count,
      packed12: b.count,
      packedBytes8: a.bytes,
      packedBytes12: b.bytes,
      packedCu8: a.cu,
      packedCu12: b.cu,
      cuLimited8: a.cuLimited,
      cuLimited12: b.cuLimited,
      byteLimited8: a.byteLimited,
      byteLimited12: b.byteLimited,
    };
  });
}
