import { strict as assert } from "node:assert";
import { encodeBase58 } from "../lib/sdk/pda";
import {
  deserializeTransactionV2,
  inspectTransactionV2Bytes,
  serializeTransactionV2,
  serializeTypedSignature,
  verifyTransactionV2Signatures,
} from "../lib/sdk/txv2";

/** A public finalized V2 block on the replacement Edgenet network. */
export const CURRENT_GENESIS = "AE5oKD8UMTERYvmqBFaUepp6YFXUHzaeZfsxm4swKqFC";
export const CURRENT_SLOT = 1513253;
export const CURRENT_BLOCKHASH = "8LpKjV6pXTte9S8ngDFFVYxmeesrCKokcMXe45mc659U";

export type Rpc = (method: string, params: unknown[]) => Promise<unknown>;

export class RpcError extends Error {
  constructor(
    readonly code: number,
    message: string,
  ) {
    super(message);
  }
}

function record(value: unknown, name: string): Record<string, unknown> {
  assert(
    value && typeof value === "object" && !Array.isArray(value),
    name + " missing or invalid",
  );
  return value as Record<string, unknown>;
}

export function verifyCurrentWire(base64: string, displayedSignature: unknown) {
  const wire = Buffer.from(base64, "base64");
  assert.equal(wire.toString("base64"), base64, "canonical base64 wire");
  const tx = deserializeTransactionV2(wire);
  assert.deepEqual(
    new Uint8Array(serializeTransactionV2(tx)),
    new Uint8Array(wire),
    "wire round trip",
  );
  assert(
    verifyTransactionV2Signatures(tx).valid,
    "typed signature verification",
  );
  assert.equal(
    displayedSignature,
    encodeBase58(serializeTypedSignature(tx.signatures[0])),
    "display signature matches wire",
  );
  return { wire, txid: inspectTransactionV2Bytes(wire).txidHex };
}

function transactionItems(value: unknown, name: string) {
  const block = record(value, name);
  assert.equal(block.blockhash, CURRENT_BLOCKHASH, name + " blockhash");
  assert(Array.isArray(block.transactions), name + " transactions");
  assert.equal(block.transactions.length, 3, name + " transaction count");
  return block.transactions.map((item, index) =>
    record(item, name + " item " + index),
  );
}

function base64Wire(value: unknown, name: string) {
  assert(
    Array.isArray(value) &&
      typeof value[0] === "string" &&
      value[1] === "base64",
    name + " tuple",
  );
  return value[0];
}

type Lookup = "rejectedWrongSize" | "accepted" | "otherError";

export type KitLookup = {
  version: string;
  decodeId: (wire: Uint8Array) => string;
  read: (id: string, historical: boolean) => Promise<unknown>;
};

function slotNumber(value: unknown) {
  return typeof value === "bigint" ? Number(value) : value;
}

async function readStatuses(rpc: Rpc, ids: string[], history: boolean) {
  const params = history ? [ids, { searchTransactionHistory: true }] : [ids];
  const response = record(
    await rpc("getSignatureStatuses", params),
    "status response",
  );
  return parseStatuses(response, ids.length).rows;
}

function parseStatuses(response: Record<string, unknown>, count: number) {
  const slot = slotNumber(record(response.context, "status context").slot);
  assert(
    typeof slot === "number" &&
      Number.isSafeInteger(slot) &&
      slot >= CURRENT_SLOT,
    "status context slot",
  );
  const rows = response.value;
  assert(Array.isArray(rows) && rows.length === count, "status count");
  return {
    contextSlot: slot,
    rows: rows.map((row, index) => {
      if (row === null) return { index, status: "missing" };
      const item = record(row, "transaction status");
      assert.equal(
        slotNumber(item.slot),
        CURRENT_SLOT,
        "status transaction slot",
      );
      const status = item.confirmationStatus;
      assert(
        status === "processed" ||
          status === "confirmed" ||
          status === "finalized",
        "invalid confirmation status",
      );
      // All three receipts were already verified against successful block entries.
      assert.equal(item.err, null, "status conflicts with block execution");
      return { index, status };
    }),
  };
}

async function readIndividual(kit: KitLookup, ids: string[]) {
  const results = [];
  for (const [index, id] of ids.entries()) {
    const read = async (history: boolean) => {
      const result = parseStatuses(
        record(await kit.read(id, history), "Kit status response"),
        1,
      );
      return { contextSlot: result.contextSlot, status: result.rows[0].status };
    };
    results.push({
      index,
      default: await read(false),
      historical: await read(true),
    });
  }
  return { version: kit.version, matchedIds: ids.length, results };
}

export async function checkCurrentEdgenet(
  rpc: Rpc,
  {
    compareVersions = false,
    compareStatusHistory = false,
    kit,
  }: {
    compareVersions?: boolean;
    compareStatusHistory?: boolean;
    kit?: KitLookup;
  } = {},
) {
  const before = await rpc("getGenesisHash", []);
  assert.equal(before, CURRENT_GENESIS, "current Edgenet genesis changed");
  const slot = await rpc("getSlot", [{ commitment: "finalized" }]);
  assert(
    typeof slot === "number" &&
      Number.isSafeInteger(slot) &&
      slot >= CURRENT_SLOT,
    "current Edgenet finalized slot",
  );
  const common = {
    commitment: "finalized",
    maxSupportedTransactionVersion: 2,
    rewards: false,
    transactionDetails: "full",
  };
  const base64Items = transactionItems(
    await rpc("getBlock", [CURRENT_SLOT, { ...common, encoding: "base64" }]),
    "base64 block",
  );
  const jsonItems = transactionItems(
    await rpc("getBlock", [CURRENT_SLOT, { ...common, encoding: "json" }]),
    "JSON block",
  );
  const displayLookups: Record<Lookup, number> = {
    rejectedWrongSize: 0,
    accepted: 0,
    otherError: 0,
  };
  const transactions = [];
  const ids: string[] = [];

  for (const [index, item] of base64Items.entries()) {
    assert.equal(item.version, 2, "block transaction version");
    const blockMeta = record(item.meta, "block transaction meta");
    assert.equal(blockMeta.err, null, "block transaction execution");
    assert(
      typeof blockMeta.fee === "number" && blockMeta.fee >= 0,
      "block transaction fee",
    );
    const raw = base64Wire(item.transaction, "base64 transaction");
    const json = record(jsonItems[index].transaction, "JSON transaction");
    assert(Array.isArray(json.signatures), "JSON signatures");
    const verified = verifyCurrentWire(raw, json.signatures[0]);
    const lookup = (maxSupportedTransactionVersion: 1 | 2) =>
      rpc("getTransaction", [
        verified.txid,
        {
          commitment: "finalized",
          encoding: "base64",
          maxSupportedTransactionVersion,
        },
      ]);
    function validateLookup(response: unknown) {
      const found = record(response, "transaction lookup by TxV2 ID");
      assert.equal(found.slot, CURRENT_SLOT, "transaction slot");
      assert.equal(found.transactionIndex, index, "transaction index");
      assert.equal(found.version, 2, "transaction version");
      const meta = record(found.meta, "transaction meta");
      assert.equal(meta.err, blockMeta.err, "transaction execution");
      assert.equal(meta.fee, blockMeta.fee, "transaction fee");
      assert.equal(
        base64Wire(found.transaction, "transaction wire"),
        raw,
        "transaction wire matches block",
      );
    }
    validateLookup(await lookup(2));
    if (kit)
      assert.equal(
        kit.decodeId(verified.wire),
        verified.txid,
        "Kit lookup ID mismatch",
      );
    ids.push(verified.txid);
    let max1: "returned" | "rejectedVersion" | "missing" | undefined;
    if (compareVersions) {
      try {
        const response = await lookup(1);
        if (response === null) max1 = "missing";
        else {
          validateLookup(response);
          max1 = "returned";
        }
      } catch (error) {
        if (!(error instanceof RpcError && error.code === -32015)) throw error;
        max1 = "rejectedVersion";
      }
    }
    try {
      const displayed = record(
        await rpc("getTransaction", [
          json.signatures[0],
          {
            commitment: "finalized",
            encoding: "base64",
            maxSupportedTransactionVersion: 2,
          },
        ]),
        "display signature lookup",
      );
      assert.equal(
        base64Wire(displayed.transaction, "display signature transaction"),
        raw,
        "display signature lookup wire",
      );
      displayLookups.accepted++;
    } catch (error) {
      if (
        error instanceof RpcError &&
        error.code === -32602 &&
        error.message.includes("WrongSize")
      )
        displayLookups.rejectedWrongSize++;
      else displayLookups.otherError++;
    }
    transactions.push({
      index,
      bytes: verified.wire.length,
      validTypedSignatures: true,
      txidLookup: "returned",
      ...(compareVersions && { versionCeiling: { max1, max2: "returned" } }),
    });
  }
  const statusHistory =
    compareStatusHistory || kit
      ? {
          default: await readStatuses(rpc, ids, false),
          historical: await readStatuses(rpc, ids, true),
        }
      : undefined;
  const individual = kit ? await readIndividual(kit, ids) : undefined;
  const after = await rpc("getGenesisHash", []);
  assert.equal(
    after,
    CURRENT_GENESIS,
    "current Edgenet genesis changed during read",
  );
  return {
    checkedAt: new Date().toISOString(),
    genesis: CURRENT_GENESIS,
    slot: CURRENT_SLOT,
    blockhash: CURRENT_BLOCKHASH,
    transactions,
    displaySignatureLookup: displayLookups,
    ...(statusHistory && { statusHistory }),
    ...(individual && { kitIndividual: individual }),
  };
}
