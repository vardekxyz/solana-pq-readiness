import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import { b58decode } from "./base58.ts";
import {
  CAP_8K,
  CAP_12K,
  ML_DSA_44_SLOT,
  modeledSize,
  PROGRAMS,
  type TxInput,
  type TxRow,
} from "./model.ts";
import { decodeWireTransaction, eq, type Instruction } from "./wire.ts";
import { replayWindows } from "./token-recurrence.ts";

const token = b58decode(PROGRAMS["Token-2022"][0]!);

export function capacity(messageBytes: number, signers: number, limit: number) {
  for (let pq = signers; pq >= 0; pq--)
    if (modeledSize(messageBytes, pq, signers) <= limit) return pq;
  return null;
}

// Token-2022 Burn, CloseAccount and BurnChecked have the authority at index 2.
// Count signed positions only. Extra accounts are not evidence of a multisig.
export function placement(signers: number, direct: Instruction[]) {
  const signed = new Set<number>();
  let matched = false;
  for (const { accountIndexes, data } of direct) {
    const length =
      data[0] === 8 ? 9 : data[0] === 9 ? 1 : data[0] === 15 ? 10 : 0;
    if (!length || data.length !== length || accountIndexes.length < 3)
      continue;
    matched = true;
    const index = accountIndexes[2]!;
    if (index < signers) signed.add(index);
  }
  const payer = signed.delete(0);
  return { matched, payer, nonPayers: signed.size };
}

function group() {
  return {
    transactions: 0,
    successful: 0,
    withLayout: 0,
    payerInAuthorityPosition: 0,
    allNonPayersInAuthorityPosition: 0,
    nonPayerSlots: 0,
    nonPayerAuthoritySlots: 0,
    capacity8: Array<number>(Math.floor(CAP_8K / ML_DSA_44_SLOT) + 1).fill(0),
    capacity12: Array<number>(Math.floor(CAP_12K / ML_DSA_44_SLOT) + 1).fill(0),
  };
}

function record(
  targets: ReturnType<typeof group>[],
  input: TxInput,
  row: TxRow,
) {
  const decoded = decodeWireTransaction(input.raw, input.rpcVersion);
  const keys = [
    ...decoded.staticKeys,
    ...input.meta.loadedWritable,
    ...input.meta.loadedReadonly,
  ];
  const positions = placement(
    row.signers,
    decoded.instructions.filter((ix) => eq(keys[ix.programIdIndex]!, token)),
  );
  assert(row.messageBytes !== null);
  for (const out of targets) {
    out.transactions++;
    out.successful += Number(row.succeeded);
    out.withLayout += Number(positions.matched);
    out.payerInAuthorityPosition += Number(positions.payer);
    out.allNonPayersInAuthorityPosition += Number(
      row.signers > 1 && positions.nonPayers === row.signers - 1,
    );
    out.nonPayerSlots += row.signers - 1;
    out.nonPayerAuthoritySlots += positions.nonPayers;
    for (const [limit, counts] of [
      [CAP_8K, out.capacity8],
      [CAP_12K, out.capacity12],
    ] as const) {
      const n = capacity(row.messageBytes, row.signers, limit);
      assert(n !== null && n < counts.length, "unexpected mixed capacity");
      counts[n] = (counts[n] ?? 0) + 1;
    }
  }
}
async function main() {
  const total = group();
  function window() {
    const top = group(),
      peer = group();
    const bySigners: Record<number, ReturnType<typeof group>> = {};
    return {
      result: { top, peer, bySigners },
      visit: (name: "top" | "peer", input: TxInput, row: TxRow) => {
        const targets = [
          total,
          name === "top" ? top : peer,
          (bySigners[row.signers] ??= group()),
        ];
        record(targets, input, row);
      },
    };
  }
  const earlier = window(),
    later = window();
  await replayWindows(earlier.visit, later.visit);
  assert.equal(total.transactions, 571);
  console.log(
    JSON.stringify(
      {
        schemaVersion: 1,
        source: "Pinned forty-block Token-2022 recurrence replay",
        scope:
          "Only modeled all-PQ overflows above 12 KiB. Signed authority positions in direct Burn, CloseAccount and BurnChecked instructions count once per signer per transaction. Other layouts are unclassified. Capacity arrays count transactions by maximum PQ signer count (array index), preserving message bytes and all remaining Ed25519 signatures.",
        total,
        earlier: earlier.result,
        later: later.result,
      },
      null,
      2,
    ),
  );
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url)
  await main();
