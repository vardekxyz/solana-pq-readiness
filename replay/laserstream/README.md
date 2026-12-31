# Helius LaserStream mainnet PQ congestion benchmark (TxV2 + ML-DSA-44)

This harness reads mainnet blocks from Helius, rebuilds every non-vote transaction as a TxV2 message with ML-DSA-44 signers, and reports which transactions would exceed the 8,192 B and 12,288 B caps. It lives in [replay/laserstream/](./) of [vardekxyz/solana-pq-readiness](https://github.com/vardekxyz/solana-pq-readiness) and uses the same byte model as [replay/blocks.py](../blocks.py).

Three modes share one decoder and byte model.

| Mode | Access | Source |
|---|---|---|
| `--mode offline` | No key | 20 saved transactions from 18 slots |
| `--mode rpc-sample` | Standard Helius key | Helius mainnet JSON-RPC `getBlock` (finalized), latest N produced blocks |
| `--mode laserstream` | Business or Professional (mainnet LaserStream) | Helius LaserStream gRPC block subscription (`blocks` filter, `includeTransactions: true`) |

[Read the 1,000-block pilot report](pilot-2026-12-26.md). [Powered by Helius LaserStream](https://www.helius.dev/laserstream). Helius provided complimentary infrastructure access for these benchmarks. SolPQ publishes the [sample and models](https://solpq.xyz/research/#helius-mainnet) and [JSON dataset](https://solpq.xyz/laserstream.json). A separate JSON-RPC check on slots 486033778 through 486033780 matched the Python byte model on 864 of 864 non-vote transactions.

## Sample seven complete UTC days with Helius JSON-RPC

[Interactive limits and signer counts](https://solpq.xyz/research/#mainnet-week) · [Study JSON](https://solpq.xyz/mainnet-week.json) · [Per-slot CSV](https://solpq.xyz/mainnet-week-slots.csv)

The weekly sampler makes about 10,080 finalized block requests plus date lookups and retries. It uses Helius RPC credits and a separate cache from the streaming journal. Configure the shared budget file below. The sampler checks project usage before date lookups and reserves uncached targets in batches of up to 250 against dailyRpcTargets. Interrupted batches retain their reservation. Resume when the next batch fits the remaining daily allocation. This limit counts targets only. Date lookups and retries consume additional credits. Use --check-budget for a preflight. Run from `replay/laserstream` with `HELIUS_API_KEY` in the environment. The Python check uses `requests` and `numpy`.

```sh
npm ci --ignore-scripts
npm run week -- 2026-12-19
python3 fixtures/check_week.py 2026-12-19 --capacity
npm run export-week -- 2026-12-19
```

The start date is inclusive. The sampler finds UTC day boundaries with `getBlockTime`, divides each day's slot range into 1,440 equal intervals and requests the midpoint slot of each interval. Repeating the command resumes missing files. An unavailable target stays in the denominator of planned slots and contributes no transactions. No neighboring block replaces it. The exporter requires at least 95% of targets each day and complete compute telemetry. It writes to `out/` by default. Pass `../../public` after the date on export to refresh the site files. Keep the date-specific cache separate when changing the model.

The Python check recomputes 17 strict overflow counts from the original wires on three fixed targets per day. It also checks packing at four adoption levels. The optional `--capacity` flag requests up to 50 additional blocks with budget exclusions. Each chart bar counts encodable transactions above its byte limit. All execution outcomes are included in the chart. The signer table can filter by historical success. The top tenth ranks blocks by total non-vote execution CU with ties resolved by ascending slot. Rates weight transactions equally, so busy blocks contribute more. A systematic sample can miss bursts or periodic flows. It cannot establish network-wide compatibility.

[Block packing](https://solpq.xyz/research/#weekly-packing) pairs each entry in `packing` with `packingOutcomes` by adoption percentage. We bucket the base58 first signature with FNV-1a modulo 100 for repeatable nested samples. Compare `over8192 - over12288` (additional wire fits) with `packed12 - packed8` (net gain after block budgets). The constrained list includes any block with a byte or CU exclusion under either cap, sorted by net gain. All other blocks gain exactly their extra wire fits. The CSV describes the full-adoption wire model only.

### Program and signer evidence

[Program rankings](https://solpq.xyz/research/#program-overflow) compare direct calls in the two stream windows and the separate weekly RPC study. Rankings count observed transactions, including failed executions. Inner calls are excluded and rows may overlap. The optional command `npm run export-week -- 2026-12-19 out --squads` re-fetches only sampled blocks with measured Squads v4 calls using the configured RPC budget. It checks each block against the cached program totals before exporting `programReplay`. The signer groups describe signatures on individual transactions. Proposal approvals can span multiple transactions. The default export stays offline and omits the breakdown.

Each stream window reports `observedMinutes`, the number of 60-second intervals with at least one observation, working backward from the latest block. A full set of bins can still contain gaps. Compare slot IDs with finalized RPC block lists before claiming completeness.

## Collect finalized blocks and publish a snapshot

Use Node.js 22.13 or newer for the SQLite journal. Run these commands from `replay/laserstream`. Provide `HELIUS_API_KEY` through the process environment for collection and the RPC check. Review [streaming rates](https://www.helius.dev/pricing) before increasing the sample. Full blocks consume credits in proportion to data volume.

```sh
npm ci --ignore-scripts
mkdir -p out
# Configure out/budget.json first, as described below.
npm run collect -- 1000 --check-budget
npm run collect -- 1000
npm run check-stream
npm run snapshot -- ../../public/laserstream.json
```

The rolling collector requires a local `out/budget.json` in the ignored output directory. Replace the example project and date with the project ID and credit cycle end from [Helius Usage](https://www.helius.dev/docs/api-reference/admin/get-project-usage). Choose a buffer larger than the expected cost of a batch. Keep the API key in the process environment.

```json
{
  "projectId": "your-project-id",
  "cycleEnd": "YYYY-MM-DD",
  "dailyBlocks": 1000,
  "dailyRpcTargets": 11000,
  "totalCredits": 5000000,
  "grpcCredits": 500000,
  "bufferCredits": 100000,
  "reservePlanCredits": 10000000
}
```

Both collectors check total project usage, gRPC usage and remaining included credits before each batch. Collection stops at 00:00 UTC on the configured cycle end date. It stops on missing telemetry, cycle changes or insufficient headroom. It reserves the whole batch against the UTC day in the local journal, including interrupted attempts. The preflight flag checks credit headroom without reserving or streaming. Keep a single journal per project. These checks cannot enforce a provider billing cap because data volume varies, reporting may lag and other clients share the account. The separate single-run benchmark commands below do not use this journal.

The subscriber streams finalized blocks from Frankfurt by default. Set `LASERSTREAM_REGION` to another supported region if needed. Each run stops after the requested number of distinct blocks (default 3, maximum 100,000). Repeated runs append to `out/mainnet.sqlite`, with one row per slot. Each row contains aggregates only. The journal keeps seven days of block times after each successful run. An interrupted run retains completed slots. Sampling can miss blocks between sessions.

The RPC check compares the first, middle, last and peak compute slots against finalized `getBlock` data. For short spans it counts missing produced blocks via `getBlocks`. Both sources use the same local transaction model. A matching result checks transport and reconstruction consistency.

Run `npm run snapshot` offline, including while collection is running, for an atomic export to `out/laserstream.json`. By default both rolling windows end at the latest observed block time and exclude the lower boundary. The export includes the latest 1,000 slot summaries. Check the observed span and gaps before comparing windows. Publishing to the static site requires reviewing the public JSON and rebuilding.

To compare exports while the journal grows, fix the end time to a whole UTC second. From `replay/laserstream`, run the following against a local journal that covers the cutoff.

```sh
npm run snapshot -- out/fixed.json --journal out/mainnet.sqlite --end 2026-12-27T07:30:00.000Z
```

The upper bound is inclusive. Blocks exactly 24 hours or seven days before it are excluded from their respective windows. The generation time changes on each run. Late arrivals and journal retention can change the sample even at a fixed cutoff. Preserve the reviewed JSON and check its slot bounds before comparing results. After replacing the public snapshot, run `pnpm disclosures --write` from the repository root and review the attribution.

### Check rolling coverage before publishing

From the repository root, inspect the latest journal or reproduce the published window with Python 3.11 or newer.

```sh
python3 scripts/stream_coverage.py replay/laserstream/out/mainnet.sqlite
python3 scripts/stream_coverage.py replay/laserstream/out/mainnet.sqlite \
  --snapshot public/laserstream.json --require day
```

The check reads slot numbers and block times in a single read-only transaction. Without a snapshot it anchors both windows to the latest block time in the journal. With a snapshot it also pins each window's first and last slot because blocks collected later can share the last second. It compares block counts, slot and time bounds, and observed minutes. It cannot verify transaction contents or reconstruct rows that have expired from the journal.

Each 60-second bin ends relative to `windowEnd`, with the lower boundary excluded. `latestRunMinutes` counts consecutive nonempty bins back from that endpoint. `longestGapMinutes` covers internal gaps only. Empty bins before the first or after the last observation count separately. Moving the endpoint can shift the bins.

Use `--require day` or `--require week` to return exit code 1 if any bin in that window is empty. A valid report otherwise returns 0. Input errors and mismatched snapshot fields return 2. Check `windowEnd` for staleness and use the RPC check for block coverage. Even 1,440 nonempty bins do not prove that every produced block was received.

### Read the results

- The denominator includes encodable non-vote transactions, including failed executions. Each post-quantum signer adds 3,734 bytes. The recovered count is `over8192 - over12288`.
- The leaderboard counts each tracked top-level program ID group once per transaction, including instructions in failed transactions. Rows can overlap. It excludes inner instructions and address-only matches.
- The packing model assigns a deterministic share of transactions by signature hash. Every signer in a selected transaction switches to ML-DSA-44. Other transactions keep their original bytes. After the wire cap, eligible transactions with compute data enter in block order. The model skips transactions that exceed remaining compute or bytes and checks compute first.
- The hypothetical 200 ms slot has a 100M CU and 5 MiB budget. Observed execution CU excludes new verification costs, contention and scheduler overhead. This experiment cannot predict execution time. Data-shred estimates pool the modeled bytes plus 56 bytes per transaction before caps and divide by 963 bytes per shred, rounding up per slot. Real entries, FEC padding and parity remain unmeasured.

## Setup

Use Node.js 22.13 or newer for all commands. The single-run benchmarks also support Node.js 20. From the repository root run

```sh
cd replay/laserstream
npm ci --ignore-scripts
```

## Replay saved transactions offline

```sh
npm run bench:offline -- --rows
```

Open the Markdown report in `out/` to compare five signer scenarios. The JSON report and rows file contain the same run’s measurements. No network or Helius key is needed after installation. In offline reports, each entry in `blocks` groups selected examples from one slot. These examples cannot establish mainnet overflow rates.

[Browse the saved transactions](https://solpq.xyz/transactions/#saved-replay) or [download the rows](https://solpq.xyz/replay-rows.json). The browser groups examples by modeled size for the selected signer scenario. Filter by program to see transactions with a matching account key. A match does not prove that the transaction called the program. For example, [open Squads v4 transactions over 12 KiB with the Wallets scenario](https://solpq.xyz/transactions/?scenario=wallets&program=Squads+v4&fit=over#saved-replay). The inspector preserves these filters when you copy a link or return to the list.

Choose **Export view (JSON)** to save only the visible rows in their displayed order. The file includes the selected filters and a `replayUrl` that reopens the view. Each row adds `modeledBytes` and `sizeBand` for the chosen signer scenario. **Download all rows (JSON)** always returns the original dataset.

Each row includes its source slot and an `inspectorUrl`. Open the link to compare the five signer scenarios in SolPQ. The Markdown report links the largest overflows to the same inspector. Saved signatures load from the published examples. Other signatures may need a node with transaction history.

With `--rows`, the CLI writes each transaction to a temporary file as it processes the sample. It publishes the JSON array when the run completes. Omit `--rows` for a summary. The reporter retains size frequencies, block summaries and up to ten overflow examples. Byte expansion compares modeled and original bytes for the same encodable transactions.

To verify every row against the Python model, install `numpy` and `requests` and run `python3 fixtures/crosscheck.py --offline`. The checker reads the newest offline rows file, checks the inspector links, transaction bytes and signer balances, then compares all five modeled sizes. Use `--out DIR` with both commands to select another output directory.

When updating the saved examples, run the offline command with `--rows` and copy that run’s `rows-*.json` to `../../public/replay-rows.json`. The offline checker also compares the published rows with the CLI output.

## Checks

```sh
npm run typecheck
npm test
```

`npm test` runs offline unit tests. They cover the slot sizes, signer scenarios, base58, compact-u16, the 20 saved replay examples (legacy, v0 and v1), gRPC re-serialization, API key redaction and region endpoints. The tests do not need a network or an API key.

## Run today: RPC sample

For either live mode, set `HELIUS_API_KEY` in the process environment through your secret manager. Keep it out of command arguments, files and reports.

```sh
npm run bench:rpc -- --blocks 3 --rows
# same as: npx tsx src/cli.ts --mode rpc-sample --blocks 3 --rows
# optional: --start-slot N to sample older finalized blocks
```

`--rows` writes one JSON row per measured transaction. Use that file with the Python cross-check below.

## Run a single LaserStream benchmark

```sh
npm run bench:laserstream -- --blocks 1000 --region fra
# same as: npx tsx src/cli.ts --mode laserstream --blocks 1000 --region fra
```

Options: `--region` `ewr|pitt|slc|lax|lon|ams|fra|tyo|sgp` (default `fra`, Frankfurt) or the matching HTTPS mainnet URL; `--endpoint URL` overrides; `--commitment confirmed|finalized` (default `confirmed`); `--timeout-s S`; `--out DIR`.

Output: `out/benchmark-<timestamp>.json` (machine readable) and `out/benchmark-<timestamp>.md` (summary). Timestamps in file names are UTC. `out/` is gitignored.

## Cross-check against the Python model

After an RPC sample with `--rows`, compare every row with `replay/blocks.py` `measure()`:

```sh
python3 fixtures/crosscheck.py
```

The script reads `HELIUS_API_KEY` from the environment, fetches the same slots, and prints the mismatch count. It needs the `requests` and `numpy` packages used by `replay/blocks.py`.

To refresh the 20 saved examples from [public/replay-examples.json](../../public/replay-examples.json):

```sh
node fixtures/fetch-examples.mjs
```

## LaserStream connection facts (Helius docs, checked Dec 26, 2026)

- SDK: `helius-laserstream` v2 (installed 2.1.0), Rust core with NAPI bindings. `@triton-one/yellowstone-grpc` also works because LaserStream is wire-compatible with Yellowstone gRPC.
- Auth: the Helius API key, sent as the gRPC `x-token` metadata header (`apiKey` in the SDK config, `xToken` in the Yellowstone client).
- Mainnet endpoints: `https://laserstream-mainnet-<region>.helius-rpc.com` for regions ewr, pitt, slc, lax, lon, ams, fra, tyo, sgp. The harness accepts only these mainnet endpoints so reports identify the correct cluster.
- Plans: mainnet LaserStream needs Business or Professional.
- gRPC block updates carry structured protobuf transactions, not raw bytes. `src/grpc-convert.ts` re-serializes them to the exact wire bytes, and the unit tests confirm byte-for-byte equality with the RPC base64 payloads for legacy, v0 and v1 transactions.

## Byte model (same as this repository's replay)

Port of `replay/blocks.py` `rebuild_message` and `replay/replay.py` `decode_wire_transaction`.

- TxV2 message: legacy, v0 and v1 transactions rebuilt as V2. Lookup-table addresses are inlined from `meta.loadedAddresses` because TxV2 has no ALTs. ComputeBudget instructions 1 to 4 move into the config header.
- ML-DSA-44 signer slot: 3,734 B = 1 B scheme tag + 1 B bump + 1,312 B pubkey + 2,420 B signature.
- Ed25519 signer slot: 65 B.
- Modeled size = TxV2 message bytes + pq x 3,734 + (signers - pq) x 65.
- Scenarios: `payer` (1 PQ signer), `sponsored` (max(n - one_off - 1, 1)), `funded` (n - one_off - unfunded), `wallets` (n - one_off), `all` (n). one_off = non-payer signer that starts at 0 lamports and ends funded; unfunded = non-payer signer at 0 before and after.
- Vote transactions are excluded, as in the study.
- Block byte expansion = sum of modeled PQ wire bytes / sum of original wire bytes in the block.

## What is live and what is modeled

The RPC and LaserStream modes read mainnet data from Helius. Offline mode uses saved transactions. The PQ sizes are modeled encodings. No ML-DSA-44 transaction executed on mainnet in these samples. A few blocks are a pipeline check, not a representative mainnet rate.

## Attribution

LaserStream reports credit Helius LaserStream. RPC reports credit Helius JSON-RPC. Offline reports identify saved examples.

## Layout

```
src/cli.ts             argument parsing, mode dispatch, output writing
src/rpc.ts             Helius JSON-RPC block sampling (read-only), key redaction
src/offline.ts         saved transactions grouped by source slot
src/laserstream.ts     LaserStream gRPC block subscriber, region endpoints
src/grpc-convert.ts    gRPC protobuf transaction -> exact wire bytes
src/wire.ts            legacy/v0/v1 wire decoder, TxV2 message rebuild
src/model.ts           signer scenarios, ML-DSA-44 / Ed25519 slot sizes, program groups
src/aggregate.ts       per-block, per-scenario and per-program stats
src/report.ts          JSON + Markdown report
src/base58.ts          base58
test/model.test.ts     unit tests
fixtures/              saved replay examples with loadedAddresses, fixture fetcher, Python cross-check
out/                   benchmark outputs (gitignored)
```

## Compare a second provider

Use the [weekly slot CSV](https://solpq.xyz/mainnet-week-slots.csv) to select identical slots. Obtain finalized mainnet `getBlock` results from the provider using base64 encoding, full transaction details, maxSupportedTransactionVersion 1 and rewards disabled. Only use the credentials intended for that provider. Store one JSON object per line locally, with fields `cluster` ("mainnet-beta"), `commitment` ("finalized"), `slot` (number) and `result` (the complete getBlock result). Omit unavailable slots. Use the same SolPQ revision as the reference model.

```sh
npm run --silent compare-input < out/blocks.ndjson > out/other.tmp && mv out/other.tmp out/other.csv
```

This offline adapter reads standard RPC records from stdin. It cannot authenticate the labels. Open [Compare another provider’s slots](https://solpq.xyz/research/#data-providers) and select the CSV to compare matched aggregates locally. Missing slots are counted separately. Differences warrant checking the input, normalization and model version before drawing conclusions about the provider.

### Register another source on the research page

Place an approved logo under `public/providers/` and a sanitized version 1 snapshot in `public/`. Add a provider to `public/providers.json` with its unique ID, name, website, logo and services. Each service needs a dataset path, exact source string, link and coverage format (`mainnetWeek` or `laserStreamDay`). Use the weekly schema for a systematic RPC sample and the window schema for streamed blocks. Include the provider's requested credit and URL if applicable. The static build checks the source, network, schema version and commitment, then reads counts and dates from each dataset. Keep credentials, account arrangements and usage logs outside this public registry.

The homepage reads the same registry. Each provider with a current, non-archived study appears once below the hero, alongside its support type. Self-funded services do not qualify. Only add an approved public logo and confirmed support terms after access starts. Do not list prospective trials. The homepage hides the row when no providers qualify.

### Disclose support for every published dataset

Set `support` on each service in `public/providers.json` according to how that sample was obtained. Use `complimentary` for free infrastructure access, `self-funded` for access purchased by SolPQ, `sponsored` for financial research sponsorship and `community` for donated data or infrastructure. Confirm that SolPQ independently designed and conducted the study before using these disclosures. Use a separate service ID and dataset path when terms change. Mark historical entries `archived: true` to preserve their original disclosure without listing them as current studies.

After exporting a public snapshot, run `pnpm disclosures --write` at the repository root. Review the JSON changes and run `pnpm build`. The build rejects missing or stale disclosures. Chart bylines take the dataset path and use its registered terms. Private reruns, local benchmark reports and raw CSV rows do not inherit SolPQ’s arrangements. Share the corresponding JSON and disclosure with any CSV.

### End or renew a support arrangement

Add a named entry to the provider’s `agreements` list and reference its `id` from each covered service’s `agreement`. Use `startedOn` (YYYY-MM-DD) for the actual start of support. Historical block dates may precede the agreement. Publish only after the start is confirmed. An omitted end date makes no promise about duration. Credits without either date stay in support history.

- For a confirmed end, set `endsAt` to an exclusive UTC timestamp such as `2030-01-01T00:00:00Z`. The browser updates at that instant and rechecks when a tab becomes visible. Before the browser clock is available, dated credits appear with their end date and no promotional treatment.
- If support has already ended without a publishable date, set `ended: true` instead. Publish that registry update. Avoid inferring dates from billing cycles.
- After support ends, current provider placements and branded bylines retire. The [support history](https://solpq.xyz/research/#provider-history) keeps the provider, type of support, disclosed dates, original credit, study links and JSON. Study pages keep source attribution. The original snapshots, measurements and reports stay intact.
- Use `archived: true` for a completed study even if the arrangement continues. Archiving one study never ends another. Renewals and new funding terms get separate agreement IDs and dataset paths. Keep older records.
- The public registry controls attribution only. Stop or renew collection and billing independently.

## Reproduce the 12 KiB and fee-density study

[Research page](https://solpq.xyz/research/#wire-pressure) · [Aggregate JSON](https://solpq.xyz/wire-pressure.json)

Use a checkout containing commit `4313c947488f80cc4816243127314ffa88bac605`. The selection reads three hash-checked files from that revision with Git. Subsequent refreshes of the rolling sample do not change this study. Run from this directory after installing dependencies and configuring the RPC budget as described above.

```sh
node --import tsx src/wire-pressure.ts --fetch
node --import tsx src/wire-pressure.ts --export
python3 fixtures/check_pressure.py
python3 fixtures/check_pressure.py --rpc
```

The fetch requests 6,168 finalized blocks plus any retries. The 5,164 weekly overflow blocks overlap five of the nine stress cases. Four more weekly slots complete the stress sample, alongside 1,000 separate LaserStream slots. It reserves targets in batches and resumes from ignored per-slot files under `out/forensics-v1/`. The exporter works offline and writes `out/wire-pressure.json`. Use a fresh cache when changing extraction logic. The offline Python check independently repacks both fee samples. The optional RPC check needs the same environment as `check_week.py`. It re-fetches at most 18 blocks including the stress cases, five stream slots and examples with high signer or creation counts. These additional requests are outside the batch counter. Only publish the aggregate file after applying provider disclosures.

`signatureSlotLowerBound` is an arithmetic histogram for the over-12-KiB rows. It holds each message fixed and computes `ceil((pqBytes - 12288) / 3734)`. Rows whose result would remove every signer are reported separately. It cannot establish that an observed signer is removable, or that modifying a transaction would preserve authority, account addresses, CPI behavior, rent, compute, or execution.

[Compare direct Token-2022 transactions](token-cohorts.md) across two 100-block samples, including matching by signer count and instruction.

[Review a third fixed Token-2022 window](token-third-window.md) with a separate
immutable artifact manifest. It is a same-provider retrospective follow-up.

### Interpretation

- **Eligibility.** The Dec 19–25 UTC midpoint sample has 10,076 available blocks. Re-fetch the 5,164 with at least one all-signer overflow above 12,288 bytes. Check the original non-vote count, execution CU and overflows at both limits. Include failed transactions. Match programs only on direct calls and classify ordered [Token-2022 instruction tags](https://docs.rs/spl-token-2022-interface/latest/src/spl_token_2022_interface/instruction.rs.html). A tag describes an attempted operation, including in a transaction that failed earlier. Each sequence family accepts exact repetitions and ignores unrelated programs. A transaction can invoke multiple programs.
- **Signer sensitivity.** For successful transactions, identify direct System Program CreateAccount destinations among nonpayer signers with zero starting balance and positive ending balance. Subtract one 3,734-byte slot per distinct matching signer, with every account key retained. A match with Token-2022 InitializeMint or InitializeMint2 requires the same destination. A balance change alone does not establish account creation. The model omits inner calls, temporary accounts closed in the same transaction, new program instructions and additional signing requirements. A [program-derived address](https://solana.com/docs/core/pda) changes authority and address semantics. No row proves that migration is possible or splitting is required.
- **Fee replay.** Re-fetch fees by RPC for the 1,000 most recent slots in the pinned stream export and, separately, nine weekly blocks selected for modeled budget drops. The latter are deliberately selected stress cases. Infer the leader share from [Solana fee rules](https://solana.com/docs/core/fees) using the paid fee less 2,500 lamports per charged signature, including Ed25519, secp256k1 and secp256r1 precompiles. Exclude out-of-band tips. Hold fees, execution CU and order fixed. Original wires and all four adoption levels use the same block budgets at both caps. Attribute exclusions to the wire cap first, then CU, then space. Rates divide total retained leader lamports by packed bytes including entry overhead or by consumed execution CU. This is a fixed-demand comparison. It does not simulate client-specific scheduling, bids for freed capacity, program changes or slot time.

### Fees in blocks that ran out of space

[Conditional fee replay](https://solpq.xyz/research/#fee-stress) · [Per-block results](https://solpq.xyz/fee-stress.json) · [Target manifest](fixtures/fee-targets.json)

The frozen sample spans finalized slots 486320433 through 486357457. It includes 37,000 successive returned blocks in the Helius RPC slot list, with 25 slot numbers absent from that response. For each block we preserved non-vote order, including failed executions. We applied the same nested signature buckets as the stream at 10%, 25%, 50% and 100% conversion, at both 8 and 12 KiB. We selected the union of blocks where any otherwise eligible transaction exceeded the remaining 5 MiB entry budget or 100M execution CU proxy. A per-transaction wire overflow alone does not qualify a block.

The union contained 113 blocks and 133,024 non-vote rows. At full conversion, 12 KiB admitted 1,870 more transactions at the individual wire check than 8 KiB. Another 2,648 transactions were excluded by the block byte limit, leaving 778 fewer packed. The modeled leader fee total rose by 42,087,524 lamports. These effects are conditional on stress selection and fixed transaction order. The model holds observed fees constant, subtracts 2,500 lamports per charged signature, and excludes tips, priority changes, extra verification cost, retries and contention. It cannot predict realized leader revenue.

Run from this directory. The first command optionally reconstructs the target manifest from the matching frozen local journal. The second uses the committed manifest and reserves RPC targets against the configured daily limit. It needs up to 113 finalized block calls plus retries and usage checks. The final command runs offline on the saved aggregates.

```sh
node --import tsx src/fee-stress.ts --select
node --import tsx src/fee-stress.ts --fetch
node --import tsx src/fee-stress.ts --export
```

Compare the compact JSON SHA-256 printed by selection with `manifestSha256`. The selection also includes a digest of the increasing slot array. Each RPC replay checks count, compute and both wire overflows against the original stream. Every selected block must reproduce a resource exclusion. The per-slot `cases` array follows the top-level scenario order. Original-wire controls packed all rows at both caps so the per-slot control is stored once. Add the registry disclosure with the root disclosure task after copying the exported JSON to public.

For a reproducible offline sensitivity check that preserves observed order first and then compares stable fee-proxy and reversed orderings, see [fee-order-sensitivity.md](fee-order-sensitivity.md). It uses the same frozen 113 selected blocks and does not make scheduler or leader-policy claims.

### Two-signer byte breakdown

For a fixed complete interval, [sustained modeled byte pressure](peak-byte-pressure.md)
ranks 15-minute aggregate windows without making another provider request.

[Wire byte breakdown](https://solpq.xyz/research/#byte-study) uses the last 1,000 slot rows of the December 26 export ending at slot 486338296. The slot range is consecutive, unlike the broader rolling sample. The study excludes votes and includes failed executions. We compare finalized RPC and LaserStream aggregates using the same rebuild code. A match checks the two inputs, and cannot establish validator acceptance.

To recover the original reference after the rolling export changes, use a checkout with the full history. From this directory, the first two commands are offline. The final command consumes 1,000 RPC block requests plus retries and usage checks. It requires the same environment, budget and journal as the weekly collector.

```sh
revision=$(git log --diff-filter=A -1 --format=%H -- ../../public/byte-study.json)
git show "${revision:?study revision missing}:public/laserstream.json" > out/byte-reference.json
node --import tsx src/byte-study.ts out/byte-reference.json
```

The runner compares time, slot, non-vote and measured counts, both overflow counts, execution CU and missing CU, signers, multi-signer counts and loaded addresses. It stops on a mismatch. The output in `out/byte-study.json` includes the SHA-256 of the compact JSON slot array in source order. Compare it with the published file before comparing totals. Use the provider disclosure task when staging a new snapshot.

Each modeled message includes the fixed header and lifetime, configuration, retained static keys, inlined addresses, instruction headers, account indexes and instruction payloads. We check the sum against the serialized message length. The modeled wire adds two 3,734-byte signer slots. Divide component totals by message totals for byte shares or by the group count for average bytes. The original wire size comes from RPC. Percentiles use nearest ranks within each group. The study does not retain transaction identifiers or estimate causal effects of lookup use.

### Reconcile sampled blocks against finalized RPC

[Slot coverage](https://solpq.xyz/research/#stream-coverage) is a fixed audit, separate from the moving day and week windows. [Download the two lists of inclusive slot ranges](https://solpq.xyz/stream-coverage.json). Expand each pair from its first through its last integer. Intersect the sampled and returned sets, then divide by the number returned. A run ends on a returned block missing from the stream. Slot numbers absent from the RPC response do not interrupt a run. Their absence alone does not establish a skipped slot.

For the December 26 sample, 40,000 of 58,878 RPC results were present. The longest run had 37,000 returned blocks. The other 18,878 RPC results fell outside the sample. Another 69 slot numbers were absent from RPC. This checks coverage against a second Helius interface. Both interfaces share a provider and cannot independently establish consensus.

With the matching local journal, configured RPC budget and credentials, run the following from this directory. The read-only audit checks usage first and requests four finalized blocks and one finalized slot list, plus any retries. Use the published ranges for offline reproduction after journal rotation.

```sh
npm run check-stream -- 486298511 486357457
```

The first, middle (zero-based index 20,000), last and highest observed compute blocks matched the stored summaries. The comparison uses the same decoder on both inputs. It does not test validator acceptance. The slot range is fixed even when a later rolling export is shown above it.

Each `summarySha256` entry corresponds to the same position in `matchedSlots`. To verify with a finalized block from RPC, compute SHA-256 of UTF-8 `JSON.stringify(summarizeSlot(block))` using this revision, without a trailing newline. The command prints each digest after the aggregate comparison passes.

### Refresh the interactive research charts

From the repository root, use the three aggregate reports produced by the
[cohort](token-cohorts.md), [window](peak-byte-pressure.md) and
[ordering](fee-order-sensitivity.md) studies. Pass only the aggregate JSON.
The exporter checks each report against its reviewed canonical digest. Review
changed inputs and their public fields before updating a digest.

```sh
python3 scripts/research_charts.py --token-cohorts "$COHORT_REPORT" \
  --peak-byte-pressure "$WINDOW_REPORT" --fee-order "$ORDER_REPORT"
pnpm disclosures --write
pnpm disclosures
```

Each index in `/peak-byte-pressure.json` identifies one window by its UTC
start in `times`. All adoption series share that order. The selected fee
replay and the rolling windows use different block populations.

### Token-2022 overflow distribution

From the repository root, run `python3 scripts/token_slot_distribution.py replay/laserstream/out/mainnet.sqlite` against a journal containing the fixed sample at commit `22e6c9e`. Compare the output with `data/token-slot-distribution.json`. The [distribution](https://solpq.xyz/token-slot-distribution.json) includes blocks with zero matches. Each transaction counts once if it has a direct Token-2022 instruction and its modeled wire exceeds 12,288 bytes. Other programs can appear in the same transaction. The top shares round the number of blocks up and rank them by matching transaction count.

### Replay the ten highest Token-2022 overflow counts

From `replay/laserstream`, run `node --import tsx src/token-peaks.ts --fetch` to read ten finalized blocks from the public Solana mainnet RPC. For offline use, replace `--fetch` with a directory of saved getBlock results named `<slot>.json` without RPC envelopes. Compare stdout with `../../data/token-peaks.json`.

Helius LaserStream supplied the fixed slot ranking. The replay checks each blockhash, direct Token-2022 count and modeled overflow count against the pinned sample. It counts only the first direct Token-2022 instruction tag per matching transaction. Reported successes and failures describe original execution. These deliberately selected blocks do not estimate network-wide prevalence.

### Signer counts in the Token-2022 volume study

The [fixed volume study](https://github.com/vardekxyz/solana-pq-readiness/blob/80cfcfa3e18ad4da0d0e60f93bdbb96396f8d9d6/data/token-holdout.json) used Helius LaserStream to rank 15,000 blocks by direct Token-2022 transaction count. It paired the ten busiest blocks with ten other blocks using direct volume, non-vote count, observed compute and slot proximity. Neither selection step used modeled overflow.

From `replay/laserstream`, run `node --import tsx src/token-volume.ts --fetch` to replay the twenty finalized blocks via the public Solana RPC. For offline replay, replace `--fetch` with a directory of saved `getBlock` results named `<slot>.json` without RPC envelopes. Compare stdout with [the pinned pairs and signer counts](token-volume.json). The published run used the wire model at `d4daba8`. A rerun uses your checked-out model.

Each measured non-vote transaction with a direct Token-2022 instruction counts once, even if it calls the program several times. Other programs can share attribution. The model assigns every signer a 3,734-byte ML-DSA-44 slot. `successfulOver12288` counts transactions that succeeded originally and exceed 12 KiB in the model. Execution outcomes predate the simulation. These selected blocks cannot establish program responsibility, signer roles or mainnet prevalence.

Of 1,139 direct transactions in the ten busiest blocks, 196 exceeded the modeled limit. Seven signers appeared in 190 of those 196. The ten comparison blocks had 10 modeled overflows among 919 direct transactions and no seven-signer transactions. All 206 modeled overflows originally executed successfully.

### Did seven-signer transactions recur?

We replayed the same twenty blocks and twenty more from the next 3,000 slots (486455000 through 486457999). The later Helius LaserStream window contained 44,316 measured transactions with a direct Token-2022 instruction. Of those, 3,084 exceeded the modeled 12 KiB limit. Only the twenty selected blocks in each window received the signer and instruction analysis.

| Window and group | Direct transactions | Over 12 KiB | Seven signers over 12 KiB | Four signers over 12 KiB |
| --- | ---: | ---: | ---: | ---: |
| Earlier busiest | 1,139 | 196 | 190 | 0 |
| Earlier comparison | 919 | 10 | 0 | 8 |
| Later busiest | 1,079 | 236 | 0 | 232 |
| Later comparison | 616 | 129 | 0 | 123 |

Two earlier blocks accounted for all 190 seven-signer transactions. Nine later blocks accounted for 355 four-signer overflows. All 355 originally succeeded. Their first direct Token-2022 instruction started with byte 8 in 343 cases and byte 15 in 12. The tag alone cannot establish what the other instructions did or which signer roles were necessary.

The follow-up used [the same selection function](https://github.com/vardekxyz/solana-pq-readiness/blob/80cfcfa3e18ad4da0d0e60f93bdbb96396f8d9d6/scripts/token_holdout.py) on a separate contiguous slot range. To reproduce selection, read the journal's ordered JSON results for those slots and pass them to `select_pairs(rows, 10)`. Only direct measured transaction count, non-vote count, observed compute and slot enter selection. The two windows differ in length, and the later pairs differ by as many as 95 direct transactions. These are descriptive comparisons of selected blocks.

Run `node --import tsx src/token-recurrence.ts --fetch` from `replay/laserstream`, or replace `--fetch` with a directory of all forty saved block results. Compare stdout with [the pinned recurrence report](token-recurrence.json). The replay verifies both ordered pair digests before requests and checks every finalized blockhash and direct transaction and overflow count. The first direct tag is -1 when instruction data is empty.

### Would separate transactions reference the same writable account?

The [overlap replay](token-overlap.json) follows 571 direct Token-2022 transactions from forty selected finalized blocks. All exceed 12 KiB with their rebuilt messages and every signer modeled as ML-DSA-44. We count only signature bytes here. Each group keeps the original payer and every required signer referenced by its top-level instructions. Instructions stay intact and in order.

| Sample | Limit | One instruction exceeds limit | Signatures fit one group | Overlap forced | Overlap avoidable |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier 20 blocks | 8 KiB | 6 | 0 | 107 | 93 |
| Earlier 20 blocks | 12 KiB | 0 | 6 | 107 | 93 |
| Later 20 blocks | 8 KiB | 9 | 0 | 316 | 40 |
| Later 20 blocks | 12 KiB | 0 | 9 | 161 | 195 |

In the later sample, 155 transactions gained a way to keep all references to each declared writable non-signer in one group at 12 KiB. None did in the earlier sample. These selected workloads do not establish a network-wide rate.

We use account indices from instruction account lists, including writable addresses loaded from lookup tables. A boundary between the first and last references to the same writable non-signer would put that account in two groups. We cut at every other boundary. If any resulting group exceeds the signature budget, merging it with a neighbor cannot help. Every partition that meets the signature budget must then repeat at least one such account across groups.

Declared writability does not establish an actual write. Avoiding overlap cannot guarantee that message bytes fit or that splitting preserves program behavior and atomicity. Signer accounts, including the payer, are excluded from the overlap check.

#### Which accounts force overlap?

We repeated the check using only the mint position in direct Token-2022 [Burn](https://docs.rs/spl-token-2022-interface/latest/spl_token_2022_interface/instruction/enum.TokenInstruction.html#variant.Burn) and [BurnChecked](https://docs.rs/spl-token-2022-interface/latest/spl_token_2022_interface/instruction/enum.TokenInstruction.html#variant.BurnChecked) instructions to constrain the cuts. We require the Token-2022 program ID, the matching tag and data length, at least three accounts, and a declared writable non-signer at the second position. All instructions and their signer requirements remain in order.

| Limit | Forced overlap | One repeated mint index suffices | Multiple mint indices needed together |
| --- | ---: | ---: | ---: |
| 8 KiB | 423 | 423 | 0 |
| 12 KiB | 268 | 246 | 22 |

At 12 KiB, 246 transactions each have a mint whose first through last burn references span more signers than the budget allows. In the other 22, no individual mint forces a cut by itself. Keeping the references for several mints together rules out every partition that meets the signature budget. All 22 came from the later sample.

All forced cases succeeded in their original form. The replay checks account positions and signature budgets only. It cannot establish that the mint was updated, that a split would fail, or that a wallet could safely submit the groups separately.

From `replay/laserstream`, run `node --import tsx src/token-overlap.ts --fetch` or replace `--fetch` with the directory of forty saved block results. Compare stdout with `token-overlap.json`.

### How many PQ signatures fit when every signer stays?

The [signer placement replay](token-placement.json) examines the 571 direct Token-2022 transactions above the modeled 12 KiB limit in the forty selected blocks. With the rebuilt message unchanged, each ML-DSA-44 signer takes 3,734 bytes and each remaining Ed25519 signer takes 65 bytes. The table counts transactions by the maximum number of PQ signers that fit.

| Wire limit | One PQ signer | Two PQ signers | Three PQ signers |
| --- | ---: | ---: | ---: |
| 8 KiB | 549 | 22 | 0 |
| 12 KiB | 0 | 15 | 556 |

We checked the third account in direct [Token-2022 Burn, CloseAccount and BurnChecked instructions](https://github.com/solana-program/token-2022/blob/main/interface/src/instruction.rs). The check requires the expected instruction data length and at least three accounts. That position counts only if it points to a required transaction signer. Each signer counts at most once per transaction, even if several instructions reference it. The fee payer counts separately.

Of 571 transactions, 567 had at least one of these layouts. In 539, every non-payer signer appeared in a checked authority position. The other transactions may use different layouts or roles. This structural check cannot tell whether an instruction ran, whether authority checks passed, or whether any signer could safely be replaced. The byte model does not establish validator acceptance.

From `replay/laserstream`, run `node --import tsx src/token-placement.ts --fetch` or replace `--fetch` with the directory of forty saved block results. Compare stdout with `token-placement.json`. Both replays use the same frozen pairs, blockhashes and count checks.

### How many ordered batches would signatures alone require?

The [batch counts](token-split.json) cover only the 571 modeled overflows above 12 KiB in the same forty selected blocks. We keep each top-level instruction intact and in order. Each batch includes the original fee payer and every original required signer referenced by its instructions, counted once each. At 3,734 bytes per ML-DSA-44 signer, 8 KiB allows two signatures and 12 KiB allows three.

| Minimum batches from signatures alone | 8 KiB | 12 KiB |
| --- | ---: | ---: |
| One instruction already exceeds the limit | 15 | 0 |
| 1 | 0 | 15 |
| 2 | 0 | 365 |
| 3 | 363 | 98 |
| 4 | 2 | 0 |
| 5 | 0 | 1 |
| 6 | 98 | 92 |
| 10 | 1 | 0 |
| 12 | 92 | 0 |

The two samples differ substantially at 12 KiB.

| Selected blocks | Modeled overflows | 1 batch | 2 batches | 3 or more batches |
| --- | ---: | ---: | ---: | ---: |
| Earlier 20 | 206 | 6 | 9 | 191 |
| Later 20 | 365 | 9 | 356 | 0 |

All 191 transactions requiring at least three batches on signatures alone came from the earlier sample. These selected blocks have different workloads and cannot establish a network-wide trend. The 15 in the one-batch row still exceed 12 KiB with their original rebuilt messages. At 8 KiB, 15 transactions contain an instruction that cannot fit even on its own under these assumptions.

We take the longest prefix that fits, then repeat. Extending a prefix can only add signers. Taking a shorter prefix cannot reduce the number of groups needed for the remaining instructions. This gives a lower bound. Message bytes, shared state, program calls, fees and atomicity may require more space or rule out splitting entirely.

From `replay/laserstream`, run `node --import tsx src/token-split.ts --fetch` or replace `--fetch` with the directory of forty saved block results. Compare stdout with `token-split.json`.
