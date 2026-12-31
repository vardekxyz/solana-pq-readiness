import { readFileSync, writeFileSync } from "node:fs";
import { aggregateFeeDensity } from "./fee-density.ts";
import {
  fetchInputs,
  inputs,
  reference,
  type Evidence,
} from "./forensic-input.ts";
import { summarizeOverflows } from "./overflow-summary.ts";
import { hashes } from "./week-provenance.ts";

function processSample() {
  const rows: Evidence[] = inputs().map((t) => {
    const row: Evidence = JSON.parse(
      readFileSync("out/forensics-v1/" + t.slot + ".json", "utf8"),
    );
    if (
      row.slot !== t.slot ||
      row.weekly !== t.weekly ||
      row.overs.length !== t.over12288 ||
      row.fees.length !== (t.fees ? t.measured : 0)
    )
      throw Error("Invalid evidence for " + t.slot);
    if (
      t.fees &&
      (row.fees.reduce((n, r) => n + r.cu, 0) !== t.observedCu ||
        row.fees.filter((r) => r.pqBytes > 8192).length !== t.over8192 ||
        row.fees.filter((r) => r.pqBytes > 12288).length !== t.over12288)
    )
      throw Error("Fee sample mismatch");
    return row;
  });
  const failed = rows.filter((b) => b.weekly).flatMap((b) => b.overs);
  const all = summarizeOverflows(failed),
    token = summarizeOverflows(failed.filter((r) => r.tokenTags.length));
  if (
    all.count !== 17204 ||
    token.count !== 9734 ||
    all.bySigners.find((r) => r.signers === 3)?.count !== 4997
  )
    throw Error("Missing weekly observations");
  function fees(blocks: Evidence[]) {
    const report = aggregateFeeDensity(blocks);
    if (report.observedFeeTooLow)
      throw Error("Investigate unexpected signature fees");
    const single = blocks.map((b) => aggregateFeeDensity([b]));
    return {
      ...report,
      firstSlot: blocks[0].slot,
      lastSlot: blocks.at(-1)!.slot,
      scenarios: report.scenarios.map((s, i) => {
        const e = s.modeled.excludedLamports;
        if (
          s.baseline.packed !== report.rows ||
          s.leaderLamportsDelta + e.byteLimited + e.cuLimited + e.overCap !== 0
        )
          throw Error("Unreconciled fees");
        return {
          adoption: s.adoption,
          cap: s.cap,
          ...s.modeled,
          leaderLamportsDelta: s.leaderLamportsDelta,
          byteLimitedBlocks: single.filter(
            (b) => b.scenarios[i].modeled.excluded.byteLimited > 0,
          ).length,
          cuLimitedBlocks: single.filter(
            (b) => b.scenarios[i].modeled.excluded.cuLimited > 0,
          ).length,
        };
      }),
    };
  }
  const stream = fees(rows.filter((b) => !b.weekly));
  const constrained = fees(rows.filter((b) => b.weekly && b.fees.length));
  if (stream.blocks !== 1000 || constrained.blocks !== 9)
    throw Error("Incomplete fee study");
  return {
    schemaVersion: 1,
    source: "Helius JSON-RPC",
    cluster: "mainnet-beta",
    commitment: "finalized",
    reference,
    methodology: {
      weekly:
        "Dec 19–25 2026 UTC. All weekly modeled overflows above 12288 bytes, including original execution failures. Token-2022 counts direct calls only. Patterns are ordered Token-2022 instruction first bytes, ignoring other programs. Top ten sequences by count.",
      candidate:
        "Successful direct System CreateAccount to a nonpayer signer, zero pre-balance and positive post-balance. Deduplicate destinations. Subtract 3734 bytes per such signer with message held fixed. No CPI, authority, address, rent or compute feasibility inferred. createdMintWithinLimit requires a matching direct Token-2022 InitializeMint or InitializeMint2 tag.",
      signatureSlotLowerBound:
        "For each over-12-KiB transaction, ceil((pqBytes - 12288) / 3734) gives the minimum ML-DSA-44 signature slots whose bytes would have to be removed with the message held fixed. Rows requiring every signer slot are reported separately because they cannot retain one signer under this arithmetic. This does not establish that a signer is removable or that a resulting transaction is valid.",
      fees: "Observed non-vote fees minus 2500 lamports per charged signature including precompiles. No tips. Original fees and consumed execution CU held constant. 5 MiB including 56 bytes per entry, 100M CU per block. Skip over-cap, then CU, then byte failures in observed order. FNV-1a first signature modulo 100 selects adoption. Ratio of sums, not mean transaction rates.",
      samples:
        "Stream uses the last 1000 slots listed in the pinned LaserStream JSON, re-fetched by RPC. Constrained uses only the nine weekly slots with a modeled budget exclusion at any adoption. These are selected stress cases.",
    },
    modelSha256: hashes([
      "forensic-input",
      "overflow-summary",
      "fee-density",
      "wire-pressure",
      "wire",
      "model",
      "packing",
      "scenarios",
      "rpc",
      "base58",
    ]),
    weekly: {
      measured: 3525525,
      tokenMeasured: 147122,
      blocks: rows.filter((b) => b.weekly && b.overs.length).length,
      all,
      token,
    },
    stream,
    constrained,
  };
}
if (
  process.argv.length > 3 ||
  !["--fetch", "--export"].includes(process.argv[2])
)
  throw Error("Expected --fetch or --export");
if (process.argv[2] === "--fetch") await fetchInputs();
else
  writeFileSync(
    "out/wire-pressure.json",
    JSON.stringify(processSample(), null, 2) + "\n",
  );
