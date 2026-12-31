import { createInterface } from "node:readline";
import { once } from "node:events";
import { transactionInput, type RpcTransaction } from "./rpc.ts";
import { analyze } from "./week-model.ts";
import { slotHeader, slotCsv } from "./slot-csv.ts";

// Consume one provider's normalized getBlock records offline. Never print input.
async function main() {
  const seen = new Set<number>();
  const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
  process.stdout.write(slotHeader + "\n");
  for await (const line of input) {
    const { slot, result, cluster, commitment } = JSON.parse(line);
    if (
      !Number.isSafeInteger(slot) ||
      slot <= 0 ||
      seen.has(slot) ||
      cluster !== "mainnet-beta" ||
      commitment !== "finalized" ||
      !Number.isSafeInteger(result?.blockTime) ||
      result.blockTime <= 0 ||
      !Array.isArray(result.transactions)
    )
      throw Error();
    const block = analyze({
      source: "rpc",
      slot,
      blockTime: result.blockTime,
      txs: result.transactions.map((t: RpcTransaction) =>
        transactionInput(t, slot),
      ),
    });
    if (!process.stdout.write(slotCsv(block) + "\n"))
      await once(process.stdout, "drain");
    seen.add(slot);
  }
  if (!seen.size) throw Error();
}
main().catch(() => {
  console.error(
    "Invalid or incomplete finalized mainnet input. Discard partial CSV output.",
  );
  process.exitCode = 1;
  process.stdin.destroy();
});
