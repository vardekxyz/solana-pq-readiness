# SolPQ methods and maintainer guide

[Research overview](README.md) · [Evidence by question](docs/research.md)

## What solpq.xyz covers

| Page | Purpose |
| --- | --- |
| [Index](https://solpq.xyz/) | Active release matrix, capability status, blockers, and searchable repository scoreboard |
| [Interop](https://solpq.xyz/interop/) | [SDK platform matrix](docs/sdk-platform-matrix.md) (JSON/CSV), downstream reader replays, payment proofs, and dependency retest queue |
| [Transactions](https://solpq.xyz/transactions/) | Mainnet V2 size simulator, wire boundary probes, transaction inspector, and SDK release matrix |
| [Roadmap](https://solpq.xyz/roadmap/) | Sourced status of live and planned Solana PQ upgrades and action items by role |
| [Ecosystem](https://solpq.xyz/ecosystem/) | Coverage across validator clients, wallets, custody providers, and exposed mainnet programs |
| [Research](https://solpq.xyz/research/) | Block space, fee curves, migration envelopes, validator storage, and [Infrastructure Lab](https://solpq.xyz/research/infrastructure/) |
| [Constellation](https://solpq.xyz/constellation/) | Separate five-check client index for multiple block proposers |
| [Sync](https://solpq.xyz/sync/) | Dependency graph, validator release tracker, SIMD protocol map, and Edgenet payment replay |
| [Pulse](https://solpq.xyz/pulse/) | Chronological feed of reviewed retests, validator releases, SIMD PRs, and project updates ([Atom](https://solpq.xyz/pulse.xml), [JSON](https://solpq.xyz/pulse.json)) |
| [Afterglow](https://solpq.xyz/afterglow/) | Registered, locked and signed stake for Blueshift's Falcon-512 checkpoints on four clusters, read live with a [saved fallback](data/afterglow.json). It never affects a score |
| [Developers](https://solpq.xyz/developers/) | Command generator, CI workflow builder, check guidance, and top shared unblockers |

Machine-readable endpoints include [`/data.json`](https://solpq.xyz/data.json), [`/readiness.json`](https://solpq.xyz/readiness.json) (`schemaVersion: 1`), [`/interop.json`](https://solpq.xyz/interop.json), [`/constellation.json`](https://solpq.xyz/constellation.json), [`/infrastructure.json`](https://solpq.xyz/infrastructure.json), [`/sync.json`](https://solpq.xyz/sync.json), and [`/txid-interop.json`](https://solpq.xyz/txid-interop.json).

### Repository badges and JSON

Open a [repository report](https://solpq.xyz/repositories/anza-xyz/agave/) and expand **Add a SolPQ badge to your README** to copy Markdown or HTML. For example, this Markdown links the badge to the evidence summary.

```md
[![SolPQ readiness for anza-xyz/agave](https://solpq.xyz/badge/anza-xyz/agave.svg)](https://solpq.xyz/repositories/anza-xyz/agave/)
```

Use lowercase GitHub names in `/badge/{owner}/{name}.svg` (image/svg+xml) and [`/repositories/{owner}/{name}.json`](https://solpq.xyz/repositories/anza-xyz/agave.json) (application/json). Both follow the latest published index, allow cross-origin GET and HEAD without credentials and return 404 for unlisted repositories. Run `pnpm reports` to generate both locally under `public/` from the checked-in scoreboard.

The JSON object has `schemaVersion: 1`. Consumers should tolerate additional fields.

| Fields | Meaning |
| --- | --- |
| `repo`, `head_sha`, `generated_at` | Original repository spelling, scanned commit and index timestamp |
| `score`, `max_score`, `track`, `source_only` | Published points and denominator. Track 1 covers transaction handling. Track 2 counts source checks only (`source_only: true`). |
| `runtime_status`, `no_reader`, `library_passed` | Feed status (PASSED, PARTIAL, FAILED, UNTESTED or null if unavailable), whether the project lacks a reader and the number of library fixtures passed (null without a library result). A library result does not establish application compatibility. |
| `source_note` | Null for a current scan. When upstream source was unavailable, the note explains why the last verified score remains. |
| `scan` | How the row relates to the latest full scan, or null without scan receipts. `status` is `current`, `retained` (a newer commit gave the same check results), `held` (a newer commit changed `held_checks`) or `unavailable`. `observed_sha` is the branch tip read at `checked_at`. `head_sha` and `score` always describe the recorded commit. `reader_retest_due` marks an outdated V2 reader result. |
| `links` | Absolute URLs for `report`, `json`, `badge` and `evidence`. Use the supplied evidence URL because forks can share a commit. |

## Quick start

With Git and Python 3.11 or newer, read bundled reports with zero third-party packages and no wallet or RPC credentials.

### Run without cloning (uvx)

```sh
uvx --from git+https://github.com/vardekxyz/solana-pq-readiness solpq report anza-xyz/agave
uvx --from git+https://github.com/vardekxyz/solana-pq-readiness solpq check . --repo owner/repo --base HEAD --json
```

You can also install the CLI into a Python 3.11+ environment with `pip install git+https://github.com/vardekxyz/solana-pq-readiness`.

### Run from a local checkout

```sh
git clone https://github.com/vardekxyz/solana-pq-readiness.git
cd solana-pq-readiness
python3 solpq.py report anza-xyz/agave
python3 solpq.py report --batch --json anza-xyz/agave anza-xyz/kit
```

`--batch --json` returns one JSON array in the exact repository order supplied. Look for the scanned commit, published score, and V2 status. When a row shows `UNTESTED`, the `no_reader` or `untested_reason` field explains why.

| Task | Jump to |
| --- | --- |
| Gate a local patch or pull request in CI | [Check your branch](#check-your-branch) |
| Understand Track 1, Track 2, and runtime caps | [How readiness is scored](#how-readiness-is-scored) |
| Add a project V2 parser or compatibility probe | [Submit a V2 reader or probe](#submit-a-v2-reader-or-probe) |
| Run the 8 KiB and 12 KiB wire boundary checks | [Test the 12 KiB target](#test-the-12-kib-target) |
| Replay scores with Lean 4 | [Verify the published scores](#verify-the-published-scores) |
| Check the research tools and generate badges locally | [Local development](#local-development) |
| Integrate SolPQ with coding agents | [AGENTS.md](AGENTS.md) |

## Check your branch

Scan a full local checkout of any repository (indexed or unlisted) against a base commit without modifying either tree:

```sh
python3 solpq.py report anza-xyz/agave
python3 solpq.py check ../agave --repo anza-xyz/agave --base HEAD
python3 solpq.py check ../agave --repo anza-xyz/agave --base origin/main --fail-on-regression --json
```

`solpq.py check` inspects tracked files on disk (including edits and deletions) plus non-ignored untracked files. It compares source subtotals only:
- Exit `0`: scan succeeded and no check regressed.
- Exit `1`: `--fail-on-regression` fired because at least one check lost points (even if another check gained points).
- Exit `2`: usage or scan error.

Useful flags:
- `--sarif`: write SARIF 2.1.0 to stdout (mutually exclusive with `--json`, preserves exit code `1` on regression).
- `--github-summary`: append a Markdown score table to `GITHUB_STEP_SUMMARY` without altering stdout or exit codes.
- `--lean`: cross-check available extraction and verdict rules against the pinned Lean toolchain.
- `--index constellation`: run the Constellation rubric instead of the post-quantum rubric.

### GitHub Actions and agent setup

Pin the [composite GitHub Action](action.yml) to a full commit SHA inside an existing workflow:

```yaml
# Use actions/checkout with fetch-depth: 2 when comparing against HEAD^1.
- uses: vardekxyz/solana-pq-readiness@<pinned-sha>
  with:
    base: HEAD^1
    sarif-file: solpq.sarif
```

You can also generate a ready-to-commit `.github/workflows/solpq.yml` for any indexed or unlisted repository (Post-quantum, Constellation, or dual-index matrix) at the [developer guide](https://solpq.xyz/developers/#ci-check), start from [public/solpq.yml](public/solpq.yml), or copy the short [AGENTS.md block](https://solpq.xyz/#add-to-your-repo).

## How readiness is scored

Every repository has `max_score = 100`. The static scanner evaluates five checks: off-curve ML-DSA-44 ATA/PDA handling (`off_curve`), hardcoded transaction wire limits of 1,232 B and 4,096 B (`wire_limit`), Ed25519 vs PQ signature assumptions (`crypto_assumptions`), ComputeBudget vs TxV2 header config (`txv2_config`), and Web3.js v2+ / Kit / ML-DSA readiness (`sdk_readiness`). See [PQ_PERFORMANCE.md](PQ_PERFORMANCE.md) for the 8 KiB vs 12 KiB review and test plan.

### Track 1: transaction-handling repositories

Validators, RPC and data services, wallets, SDKs, explorers, indexers, and `tx_lifecycle` repos split 100 points evenly between static source checks and runtime evidence:

- Source checks (up to 50 points, `source_points = source_score // 2`): each check scores 10 for PASS, 5 for PARTIAL, and 0 for FAIL. Full credit on `crypto_assumptions` requires PQ signature support without hardcoded 64-byte signature sizes; absence of classical coupling without PQ support earns 5 points. Validators receive partial credit on `wire_limit` when size handling and an unresolved cap appear together.
- V2 8 KiB runtime pass (+20 `runtime_points`): requires passing every valid V2 fixture in [compat/wires.json](compat/wires.json) on the highest tested stable build or pinned source reader.
- 12 KiB wire support (+10 `kib12_points`): requires both a V2 8 KiB pass and passing 12,288 B wire probes without an 8,192 B cap.
- PQ signing/verification runtime (+20 `pq_runtime_points`): requires both a V2 8 KiB pass and verified post-quantum signing and verification runtime tests in a stable release.

| V2 status | Evidence | Overall Track 1 score |
| --- | --- | --- |
| `PASSED` | Selected build passed all 4 valid 8 KiB V2 fixtures | `source_points` (/50) + 20 (+ 10 for 12 KiB + 20 for PQ runtime) |
| `PARTIAL` | Build read at least one V2 wire (for example read-only) without a full pass | `source_points` (/50) |
| `FAILED` | Build read 0/4 valid V2 fixtures | `source_points`, capped at 30 |
| `UNTESTED` (`library_test`) | Underlying transaction library read 0/4 valid V2 fixtures | `source_points`, capped at 30 |
| `UNTESTED` (`no_reader`) | No shipped raw-transaction reader found at scanned commit | Up to 50, grade `SOURCE`, excluded from tested reader average |
| `UNTESTED` | No comparable runtime test yet ([compat/untested.json](compat/untested.json)) | `source_points` (/50) |

### Track 2: programs and tools (`source_only: true`)

On-chain programs, IDLs, and frameworks without a wire reader earn 20, 10, or 0 points per check (up to 100). Any `FAIL` in `off_curve`, `wire_limit`, or `crypto_assumptions` caps Track 2 at 60. Track 2 entries carry grade `SOURCE` and are excluded from the Track 1 tested reader average.

### Grades, feeds, and freshness rules

Readiness bands map scores to `BROAD` (80-100), `MODERATE` (50-79), `LIMITED` (25-49), and `MINIMAL` (0-24), with `SOURCE` reserved for `no_reader` rows. The JSON feed exposes `source_score` (raw /100), `source_points`, `runtime_points`, `kib12_points`, `pq_runtime_points`, `runtime_status`, `score`, `max_score`, `grade`, and `runtime_evidence` (including optional unscored `experimental` results).

On the decision dashboard ([`/readiness.json`](https://solpq.xyz/readiness.json), `schemaVersion: 1`), compatibility rates use a 30-day freshness window ending at the later of the index snapshot date and the saved SDK channel observation. Kit and web3.js entries also require a current matching npm registry tag; older or unmatched observations stay visible as stale without altering published scores.

## Submit a V2 reader or probe

SolPQ tests transaction decoders in [compat/](compat/) against seven saved wires in [compat/wires.json](compat/wires.json): three controls (legacy 215 B, v0 599 B, v1 1,019 B) and four finalized Edgenet V2 transactions (3,898 B, 3,906 B, 4,013 B, and 8,192 B), plus 46 edge and negative vectors in [compat/invalid.json](compat/invalid.json) (34 invalid cases and 12 valid limit cases).

To qualify for runtime credit in [compat/projects.json](compat/projects.json):
1. The decoder must ship in the project's repository or published package and parse raw transaction bytes into a transaction object.
2. SDK probes must prove an exact byte-for-byte round trip. Validator parsers only decode, so they have no round trip to check.
3. The function must pass its control wires (legacy and v0 by default; `legacy` only for BitGo, or `v2` for V2-specific parsers like `pq402/pq402`) to verify the harness reaches the actual decoder.
4. Every mapped build, source blob hash, lockfile pin, and fixture SHA-256 digest is locked in [compat/projects.json](compat/projects.json) and [compat/runtime-suite.json](compat/runtime-suite.json). A refresh aborts if a pin changes until `compat/run.py` re-runs and outcomes are reviewed.

What does not earn runtime points:
- Experimental, canary, next, alpha, or beta releases (recorded under `experimental` for visibility only).
- Read-only inspectors or functions that decode without returning the transaction (they can record `PARTIAL` or `FAILED`, never `PASSED`).
- Transitive library passes where the project's own code never ran (a failing library still caps the project at 30 via `library_test`, whereas a passing library earns 0 points until the project itself is probed).
- Private methods, v1-only helpers, callers that cap `maxSupportedTransactionVersion`, stream conversions, and unrelated benchmarks.

Run existing probes or refresh a single repository locally:

```sh
python3 compat/run.py --list-probes
python3 compat/run.py --check
python3 compat/run.py --repo solana-foundation/explorer
python3 compat/run.py --only apps
```

Each compatibility probe has a 20-minute limit including dependency installation. The separate PQ verifier allows five minutes for installation and two for verification. A timeout stops publication. If the project manifest changed, run a full refresh with `python3 compat/run.py` so old rows cannot inherit new pins.

Selective runs attach their own UTC `tested_at` in [compat/results.json](compat/results.json) while leaving other rows untouched. To request a rescore or submit a new reader probe, open a [rescore issue](https://github.com/vardekxyz/solana-pq-readiness/issues/new?template=rescore.yml) or a pull request with the pinned probe and lockfile.

## Test the 12 KiB target

[SIMD-0742](https://github.com/solana-foundation/solana-improvement-documents/pull/742) sets an 8,192-byte transaction limit on Edgenet. SolPQ models the [roadmap's 12 KB target](https://solana.com/news/solana-accelerates-post-quantum-roadmap-to-february-including-consensus) (proposed for V1 and V2 in open [SIMD-0791](https://github.com/solana-foundation/solana-improvement-documents/pull/791)) as 12,288 bytes. Compare payload headroom at both caps in the [size simulator](https://solpq.xyz/transactions/#simulator).

Run the offline signed wire boundary checks with Node.js 22, pnpm 9, and Python 3.11+:

```sh
pnpm install --frozen-lockfile
npm ci --prefix compat/js --ignore-scripts --no-audit --no-fund
python3 compat/run.py --boundaries
```

The [boundary generator](compat/js/boundaries.mjs) constructs 15 locally verified synthetic ML-DSA-44 transactions across 1, 2, and 3 signers at -1, 0, and +1 byte around 8,192 B and 12,288 B using public test seeds and a dummy blockhash (never fund those addresses). [compat/boundaries.json](compat/boundaries.json) records read errors, wrong versions, size refusals, and serialization failures across seven JS builds; [compat/sizes.json](compat/sizes.json) records exact-at-limit probes at 8,192 B and 12,288 B for project readers. An offline round trip never establishes validator acceptance.

## Check a project verifier

Run `python3 compat/run.py --pq-verify pq402/pq402` with Python 3.11+, Node 22 and npm. The runner installs the locked release in a temporary directory with package scripts disabled. It prints a JSON receipt with the package integrity, input digests, timestamp and results for all six saved vectors. Redirect stdout to save the receipt.

Exit 0 means every signature check matched its expected outcome. Exit 1 means at least one check failed or errored. Exit 2 means setup or report validation failed. A decoder error never counts as a rejected signature.

Add `--check` to compare the receipt with the saved baseline, ignoring only the run timestamp. In this mode, exit 0 means the receipt matches and exit 1 means it changed. The original PQ402 0.11.1 run (52875746291) verified two valid transactions and rejected all three negative controls. Its decoder refused the 8,730-byte transaction at its 8,192-byte limit.

This probe measures verification only. It leaves saved results and scores unchanged. PQ runtime credit still requires both signing and verification in a stable release and a complete V2 pass.

### Replay eligibility for PQ runtime points

The scorer reads [reviewed receipts](compat/pq/receipts.json) separately from V2 reader results. The inventory is empty. No current release has an approved signing and verification measurement.

The first supported receipt format covers direct, locked npm releases. Admission requires independent review of a measured run and pins for the release, signer, verifier and complete receipt. Offline replay checks the repository and package against the selected V2 reader, the installed release identity against the lockfile, and the fixture digest against the pinned suite. It compares all four deterministic ML-DSA signing slots with known answers and checks three valid and three invalid transactions. A full V2 pass remains mandatory.

Full and selective reader refreshes validate the receipts before writing. They cannot add or replace an approval. A missing approved receipt, stale pin or mismatched outcome stops replay. Source builds, library results and verification-only reports cannot supply these points.

## Verify the published scores

Install [Elan](https://lean-lang.org/install/) and the pinned Lean 4 toolchain before refreshing either index or running the full Python test suite:

```sh
elan toolchain install leanprover/lean4:v4.36.0
python3 verification/check.py
```

[verification/Scores.lean](verification/Scores.lean) independently derives all five check verdicts from each row's `scanner_inputs`, recounts per-fixture runtime outcomes, verifies scores and grades, and proves that a 100/100 PQ score requires a clean PQ-native source subtotal, a full 8 KiB V2 pass, 12 KiB support without an 8 KiB cap, and verified PQ signing/verification runtime tests. Every theorem includes a concrete example, and [tests/test_lean_proofs.py](tests/test_lean_proofs.py) plants 93 deliberate mistakes into the scoring rules and extraction logic one at a time, requiring Lean to reject each one.

### Reproduce a source check

With Git, GitHub access, and the pinned Lean toolchain (`leanc`), replay any published row from its recorded commit:

```sh
python3 -m verification.replay pyth-network/pyth-crosschain
python3 -m verification.replay anza-xyz/agave --index constellation
```

Replay clones the published commit into a temporary directory, runs both Python and Lean extractors, and compares the source digest (`source_check.sha256`), recorded matches, evidence lines, scores, and grades against the snapshot.

On every fresh scan, [verification/Source.lean](verification/Source.lean) walks files and masks comments and strings independently. [verification/Scopes.lean](verification/Scopes.lean) checks all five Constellation checks per brace-delimited block, while [verification/PQ.lean](verification/PQ.lean) and [verification/Dependencies.lean](verification/Dependencies.lean) cross-check 8 of 22 PQ inputs (including signer abstractions, PQ references, compute budgets, and SDK dependencies). Fourteen PQ inputs remain Python-only (including off-curve handling, wire limits, and transaction headers), and both implementations share Python preprocessing for Rust test blocks, quoted RPC methods, non-transaction ML-DSA usage, renamed or wrapped compute budget calls, and Go-to-TS rewrites. Two archived Switchboard rows at `2121341f` predate source receipts and have their historical verdicts pinned in the verifier. Static agreement proves scoring consistency, not runtime compatibility.

## Constellation readiness

The separate [Constellation index](https://solpq.xyz/constellation/) scores the indexed repositories against client patterns relevant to the [New Constellation proposal](https://acrux.computer/paper/new-constellation-v1.0.pdf#page=26) without affecting post-quantum scores.

```sh
python3 solpq.py report anza-xyz/kit --index constellation
python3 solpq.py check ../kit --repo anza-xyz/kit --index constellation --base HEAD --lean --fail-on-regression --json
```

| Check | 10 points | 20 points |
| --- | --- | --- |
| Fee efficiency | Sets a priority fee or compute limit | Sets both |
| Dynamic compute | Estimates or reads compute usage | Also sets a limit after the estimate in the same scope |
| Expiry and retries | References blockhash lifetime or retry controls | Shows both |
| Routing | Sends to multiple leaders | Calls a multi-proposer submission method |
| Bundle handling | Simulates a bundle or checks bundle status | Also checks transaction confirmation afterward |

The scanner inspects brace-delimited blocks and file top levels, skipping RPC-handler and response-type folders. No released Solana SDK exposes a multi-proposer submission call yet, so routing currently tops out at 10 points. Refresh the full snapshot with `python3 constellation.py` (or `--checkouts <root>` to reuse clean clones); the export lives at [data/constellation.json](data/constellation.json).

## Edgenet validator compatibility

Run the offline [Edgenet lab](docs/edgenet-lab.md) for fixture verification and modeled adoption (`pnpm edgenet:test` or `pnpm edgenet:lab`). Live RPC comparisons are opt-in and never alter readiness scores.

### Historical RPC format probe

Compare five finalized Edgenet transactions against the RPC schema proposed in [Agave block-production #131](https://github.com/anza-xyz/agave-block-production/pull/131) (`6f54b24`):

```sh
pnpm -s edgenet --expect baseline
pnpm -s edgenet --expect upgraded
```

Append `--kit /path/to/kit/packages/kit/dist/index.node.cjs` to replay responses through a trusted local build of [Kit with TxV2 support](https://github.com/anza-xyz/kit/pull/2298).

### Current Edgenet receipts and lookup history

Because the public Edgenet endpoint now runs a newer genesis, use the separate read-only current-network probe for finalized V2 blocks:

```sh
pnpm -s edgenet:current
pnpm -s edgenet:current --compare-versions
pnpm -s edgenet:current --compare-status-history
pnpm -s edgenet:current --compare-kit-status
```

In the December 29, 2026 observations (`data/edgenet-version-ceiling.json`, `data/edgenet-status-history.json`), all three finalized V2 transactions at slot 1,513,253 returned matching bytes at `maxSupportedTransactionVersion: 2`, failed at version ceiling `1`, returned `WrongSize` when queried by display signature, returned three nulls on default `getSignatureStatuses`, and returned three finalized results with `searchTransactionHistory: true`.

### TxV2 RPC and indexer format matrix

[`/txid-interop.json`](https://solpq.xyz/txid-interop.json) documents an offline parser and storage test matrix for the Agave `6f54b247` / SDK `68650ae7` TxV2 transaction-ID prototype. A V2 message hash (64 hex chars) is padded with 32 bytes of `0xff` into a 64-byte lookup key whose Base58 length varies (86 chars for the leading-zero fixture, 88 chars for the captured Edgenet V2 wire), so indexers must validate decoded byte widths rather than assuming fixed 88-char strings.

## Interop and downstream replays

All interop probes verify pinned source hashes and lockfiles offline unless a live flag is passed. Run package retests that execute third-party npm or Cargo code in disposable environments without credentials.

| Replay | Commands | Recorded output |
| --- | --- | --- |
| V2 payment replay (Explorer + Rust reader) | `npm ci --ignore-scripts --prefix compat/apps && npm ci --ignore-scripts --prefix compat/js && node compat/apps/payment.mjs` | [data/interop-payment.json](data/interop-payment.json) |
| Experimental Kit Edgenet receipt | `npm ci --prefix compat/js --ignore-scripts && node compat/js/payment.mjs` | [`/payment.json`](https://solpq.xyz/payment.json) |
| Durable-nonce wire buffers & Kit lifetime replay | `tsx replay/nonce-buffer-cli.ts` and `pnpm -s nonce:reader --check` | [`/nonce-buffer.json`](https://solpq.xyz/nonce-buffer.json), [`/nonce-reader.json`](https://solpq.xyz/nonce-reader.json) |
| Downstream reader suites (node, native, rust, stream) | `python3 scripts/downstream.py --check` or `python3 scripts/downstream.py --group node --output /tmp/downstream.json` | [Interop downstream](https://solpq.xyz/interop/#downstream) |
| Targeted app/wallet probes (Allbridge, Squads, MetaMask Snap, LI.FI, fee rounding) | `node compat/apps/allbridge.mjs --compare`, `node compat/apps/squads.mjs --compare --json`, `node compat/apps/snap.mjs --compare --json`, `node compat/apps/lifi.mjs --compare --json`, `node compat/apps/fee-rounding.mjs --check --json` | `data/*-reader.json`, `data/fee-rounding.json` |
| Dependency & SDK release retests | `python3 scripts/resolve_dependencies.py --check`, `python3 scripts/validator_deployments.py --check`, `python3 scripts/interop_retest.py --unreviewed --fail-on-regression --output /tmp/interop-retest.json` | [data/reviewed-retests.json](data/reviewed-retests.json) |

To publish a reviewed retest artifact from [interop-retest.yml](.github/workflows/interop-retest.yml) or refresh public npm channels:

```sh
pnpm pulse:archive
python3 scripts/publish_retest.py interop-retest.json --run-id "$RUN_ID" --commit "$RUN_HEAD_SHA"
python3 scripts/export_channels.py --report "$ARTIFACT_DIR/interop-retest.json"
```

Pass `--source` or `--source-dir` to the targeted app probes (`allbridge.mjs`, `squads.mjs`, `snap.mjs`, `lifi.mjs`, `nonce:reader`) to verify against local copies of the pinned upstream files offline.

## Local development

### Preflight, privacy guard, and Python tests

Run the offline privacy guard, CI preflight, and Python test runner (requires Python 3.11+, PyYAML or Ruby for workflow checks, and pinned Lean 4 for full `run_tests.py`):

```sh
python3 scripts/check_public.py
python3 scripts/ci_preflight.py origin/main
python3 scripts/run_tests.py
```

For targeted unit tests without building Lean, run individual modules such as `python3 -m unittest tests.test_cli tests.test_public_guard tests.test_rescan`.

### Research tools and publication inputs

Use Node.js 22 and pnpm 9.15.9. The following commands need no wallet or RPC access.

```sh
pnpm install --frozen-lockfile --ignore-scripts
pnpm typecheck
pnpm reports
python3 -m unittest tests.test_web_export
```

See the [version 1 export contract](docs/web-export.md) for a reproducible bundle from a specific commit. Generated badges and reports are local outputs. The hosted dashboard has separate browser and publication checks.

## Data and reports

The [refresh log](REFRESH.md) tracks score movements, commit changes, and unverified branch tips.

| Pipeline | Scripts and inputs | Notes |
| --- | --- | --- |
| Scoreboard & daily rescan | [audit.py](audit.py), [scripts/rescan.py](scripts/rescan.py), [scripts/upstream.py](scripts/upstream.py), [scripts/verify_revisions.py](scripts/verify_revisions.py), [scripts/branch_evidence.py](scripts/branch_evidence.py) | `audit.py` enforces `compat/run.py --check` and `compat/matrix.py` before writing [data/scoreboard.json](data/scoreboard.json) and [AUDIT_SUMMARY.md](AUDIT_SUMMARY.md). Use `audit.py --missing` after adding new repos. After a full scan, [scripts/scan_coverage.py](scripts/scan_coverage.py) records fresh, retained, held and unavailable rows from the saved receipts of the declared scan window. |
| Sync, infra graph & Pulse | `scripts/infra_manifests.py`, `scripts/validator_releases.py`, `scripts/infra_gates.py`, `scripts/protocol_map.py`, `scripts/project_updates.py`, `scripts/sync_baseline.py`, `pnpm pulse:archive` | Populates `/infrastructure.json`, `/sync.json`, and `/pulse.json`. Run `pnpm pulse:archive` before refreshing inputs. |
| Mainnet replay, fees & capacity | [replay/blocks.py](replay/blocks.py), [replay/capacity.py](replay/capacity.py), [replay/fees.py](replay/fees.py), [replay/inclusion.py](replay/inclusion.py), [replay/proposers.py](replay/proposers.py), [replay/laserstream/](replay/laserstream/) | Offline `--check` modes verify saved JSON/CSV fixtures. LaserStream harness (`replay/laserstream/`) matches Python `measure()` on 864/864 non-vote transactions; powered by complimentary [Helius LaserStream](https://www.helius.dev/laserstream) access. |
| Validator storage & benchmarks | [scripts/validator_demand.py](scripts/validator_demand.py), [docs/validator-bench.md](docs/validator-bench.md), [docs/validator-io.md](docs/validator-io.md), [bench/README.md](bench/README.md) | Reproduces [data/validator-demand.json](data/validator-demand.json) (and `--followup`), scratch I/O, Agave SigVerify, and Linux telemetry. |
| Migration, coverage & exposure | [scripts/migration.py](scripts/migration.py), [scripts/migration_envelope.py](scripts/migration_envelope.py), `scripts/coverage.py`, [mainnet.py](mainnet.py), [protocol evidence](data/protocol-map.json) | Tracks validator stake shares (`data/clients.json`), benchmark digests (`data/benchmarks.json`), key-registry capacity envelopes, and mainnet bytecode exposure. |
| Transaction fixtures | [lib/sdk/](lib/sdk/) | Offline transaction serialization and verification helpers. Types derive from [vardekxyz/solana-pq-sdk-stack](https://github.com/vardekxyz/solana-pq-sdk-stack/blob/aa0e180b6f0dfa5d4057e4b7b74f4ce47fab1940/packages/wallet-standard-pq/src/types.ts). |

Primary-source benchmark receipts (Dec 22, 2026) cover Jito bundle breakage, Falcon-512 differential fuzzing, Firedancer QUIC and Rotor fanout, STARK vote aggregation, and the SIMD-0772 ML-DSA-44 QUIC datagram verifier ([`vardekxyz/simd-0772-verifier`](https://github.com/vardekxyz/simd-0772-verifier) at `008d6ffe`, v0.2.0 updated for the merged 44-byte header). Receipts separate measured from modeled figures and never change repository scores.

To refresh tracked pull requests, deployment receipts, and offline replay checks in sequence:

```sh
python3 scripts/refresh_prs.py data/scoreboard.json
python3 scripts/refresh_prs.py data/constellation.json
python3 scripts/measure_prs.py data/scoreboard.json data/constellation.json
python3 scripts/verify_snapshot.py --record
uv run --with requests --with numpy replay/blocks.py --check
uv run --with requests --with numpy replay/capacity.py --check
uv run --with requests --with numpy replay/fees.py --check
uv run --with requests --with numpy replay/inclusion.py --check
uv run --with requests --with numpy replay/proposers.py --check
python3 scripts/migration.py
uv run --with requests --with numpy scripts/migration_envelope.py
uv run --with requests --with numpy replay/replay.py --check
```

### Retain published score history

The rescan proposal archives the published base before adding new scores. For a manual refresh, use a full checkout, run `git fetch origin main`, verify the new publication signatures on GitHub, then run `node --experimental-strip-types scripts/scoreHistory.ts --write origin/main` with Node 22. Review and include `data/score-history.json` in the same PR. A new snapshot becomes eligible once it lands on main and has a permanent commit link.

The archive uses the last first-parent publication per timestamp since the two-track model. Missing repositories break comparisons. Changes to scanner, publication or runtime inputs also start a new baseline, even when the scoring formula itself might be unchanged. The browser suite replays each roster and checks completeness through the published base for scoreboard and archive changes. Other PRs replay through the last retained publication.

### Answer rescore requests

Each report links to a prefilled [public form](.github/ISSUE_TEMPLATE/rescore.yml). When someone submits it, [Answer rescore requests](.github/workflows/rescore.yml) reads the Repository field and ignores the rest. The name must match the index. The scan uses the listed branch at one resolved commit, and [scripts/rescore.py](scripts/rescore.py) replies in a single comment.

| Status | Meaning |
| --- | --- |
| Unchanged | Both indexes match the published rows. |
| Changed, waiting for review | The source gives other results. Nothing is published yet. |
| Held for evidence | The source changed, but a saved V2 test or source review covers the older commit. |
| Unavailable | GitHub does not serve the listed branch. |
| Not checked | A step failed. This is never reported as unchanged. |
| Already scanned, already being scanned, daily limit reached, not in the index | No scan started. |

Requests are admitted one at a time, and up to 100 can wait. Each decision is saved in our own comment before the next request is read, so editing an issue changes neither the limits nor the duplicate check. An account gets three scans a day and everyone together gets twenty. A source result for the same commit, scanner and published rows is reused for 90 days. The release lookup behind the V2 guidance is repeated and dated. The job that reads upstream source has no write access. The jobs that comment never see upstream files and check every value against the index.

The workflow never closes, labels or edits an issue, and it changes no score. To publish, run [Rescan repositories](.github/workflows/rescan.yml) and review its pull request. For a held row, renew the evidence in `compat/` first. To repeat a failed or limited request, start **Answer rescore requests** on `main` with the issue number.

### Recover a rescan snapshot

If [Rescan repositories](.github/workflows/rescan.yml) completed its scan and GitHub denied PR creation, inspect the diff in the proposal job summary and record the exact `BASE`, `SNAPSHOT`, and `TREE` IDs. Stop if the branch moved, `main` advanced, or another PR covers the refresh. From a clean checkout, create a signed cherry-pick branch that preserves the original bot author:

```sh
(
  set -eu
  git fetch origin main rescan/daily
  test -z "$(git status --porcelain)"
  test "$(git rev-parse origin/main)" = "${BASE:?}"
  test "$(git rev-parse origin/rescan/daily)" = "${SNAPSHOT:?}"
  test "$(git rev-parse "$SNAPSHOT^")" = "$BASE"
  test "$(git rev-parse "$SNAPSHOT^{tree}")" = "$TREE"
  git switch -c "refresh/$SNAPSHOT" "$BASE"
  git cherry-pick -S "$SNAPSHOT"
  git verify-commit HEAD
  test "$(git rev-parse HEAD^{tree})" = "$TREE"
)
```

Open that signed branch through normal PR checks with the run link, coverage limits, and score changes, leaving revision receipts out of the PR. Verify a retained receipt with `python3 -m scripts.verify_revisions RUN_ID`. This requires GitHub API access. Add `--legacy` for the original repository. Private or expired artifacts may be inaccessible.

## Repository layout

| Path | Contents |
| --- | --- |
| `solpq.py` | Zero-dependency CLI (`report` and `check`, JSON/SARIF/GitHub Summary output) |
| `audit.py`, `constellation.py`, `mainnet.py` | PQ scanner, Constellation scanner, and mainnet program exposure collector |
| `compat/` | Pinned SDK, validator, wallet, and 36 project V2 reader harnesses, wires, and recorded outcomes |
| `verification/` | Lean 4 proofs (`Scores.lean`, `Source.lean`, `Scopes.lean`, `PQ.lean`, `Dependencies.lean`) and replay runners |
| `data/` | Canonical scoreboard, Constellation, interop, Pulse history, validator demand, and benchmark JSON snapshots |
| `replay/` | Mainnet block, capacity, fee, inclusion, proposer, durable-nonce, and Helius LaserStream replay harnesses |
| `scripts/` | CI preflight, privacy guard (`check_public.py`), rescan, interop retest, downstream runner, and parallel test runner |
| `lib/`, `public/` | Research models, SDK helpers, data extracts and report inputs |
| `docs/`, `bench/` | Runbooks ([Edgenet lab](docs/edgenet-lab.md), [SDK platform matrix](docs/sdk-platform-matrix.md), [validator I/O](docs/validator-io.md), [Squads workflow](docs/squads-workflow.md)) and Agave benchmark harness |
| `tests/` | Python unit tests, proof checks and Edgenet fixtures |

## Vardek post-quantum repositories

Related tools, formal specifications, and benchmarks maintained under [`vardekxyz`](https://github.com/vardekxyz):

| Repository | Scope |
| --- | --- |
| [vardekxyz/solana-txv2](https://github.com/vardekxyz/solana-txv2) | Zero-dependency TypeScript reader and writer for SIMD-0759 V2 transactions with ML-DSA-44 signers |
| [vardekxyz/solana-pq-sdk-stack](https://github.com/vardekxyz/solana-pq-sdk-stack) | TypeScript PQ SDK stack (`@solana/wallet-standard-pq`, `@solana/siws-pq`, `@solana/anchor-pq`) |
| [vardekxyz/solana-pq-migrate](https://github.com/vardekxyz/solana-pq-migrate) | ML-DSA-44 wallet migration CLI, SDK, and TxV2 preflight linter |
| [vardekxyz/txv2-lean](https://github.com/vardekxyz/txv2-lean) | Lean 4 formal specification of the TxV2 wire format and invariants |
| [vardekxyz/solana-pq-formal-proofs](https://github.com/vardekxyz/solana-pq-formal-proofs) | Lean 4 proofs for SIMD-0781, SIMD-0782, SIMD-0784, and slot-scoped pubkey deduplication |
| [vardekxyz/simd-0772-verifier](https://github.com/vardekxyz/simd-0772-verifier) | Rust FIPS 204 reference verifier and conformance suite for SIMD-0772 |
| [vardekxyz/solana-pq-benchmarks](https://github.com/vardekxyz/solana-pq-benchmarks) | FN-DSA-512 SigVerify, DeFi replay, and SIMD-0781 shredder and fee-curve stress benchmarks |
| [vardekxyz/solana-pq-tpu-bench](https://github.com/vardekxyz/solana-pq-tpu-bench) | 4-suite Rust TPU, QUIC ingress, SigVerify, and Firedancer ring benchmark (8 KiB vs 12 KiB) |
| [vardekxyz/solana-pq-wallet-bench](https://github.com/vardekxyz/solana-pq-wallet-bench) | 4-tier PQ wallet-signing benchmark (Native Rust, Browser WASM, Pure JS, Cortex-M4 / Ledger SE) |
| [vardekxyz/edgenet-txv2-sig-harness](https://github.com/vardekxyz/edgenet-txv2-sig-harness) | Reproducible Rust, TypeScript, and Lean 4 breakage harness for Edgenet TxV2 signatures |

## Contributing

If your project is missing from the index, [nominate a public repository for manual review](docs/research.md#nominate-a-repository). Include the upstream URL and public evidence of its Solana use.

To raise a project's score, follow the remediation steps in its report or the [developer guide](https://solpq.xyz/developers/#raise-your-score), then choose **Request a rescan** in the report. See [Answer rescore requests](#answer-rescore-requests). To contest a score or report a false positive, [open an issue](https://github.com/vardekxyz/solana-pq-readiness/issues/new) with the report URL, scanned commit, check name, and exact source lines (plus package version and fixture for runtime discrepancies). Strip credentials and local paths from any logs.

For code contributions, open a pull request against `main` describing the before/after behavior and the checks you ran. Keep local scratch experiments inside `.scratch/`.

| Change area | Files and required checks |
| --- | --- |
| CLI | Edit [solpq.py](solpq.py) and run `python3 -m unittest tests.test_cli`. |
| Scanner or scoring | Add a regression test in [tests/](tests/), update the matching [Lean rules](verification/), and run `python3 verification/check.py`. |
| Publication inputs | Run `pnpm typecheck`, `pnpm reports`, and `python3 -m unittest tests.test_web_export`. Verify the [export](docs/web-export.md) at the reviewed commit. |
| Runtime compatibility | Pin the version and fixture in [compat/](compat/), run `python3 compat/run.py --check`, and follow [Data and reports](#data-and-reports) when updating recorded outcomes. |

## License and brand assets

First-party code and documentation authored for this repository are licensed under the [MIT License](LICENSE), which does not grant trademark rights. Earlier revisions include site assets and third-party logos. See the [source and contributor record](docs/provenance/README.md). See [NOTICE](NOTICE) for attribution, trademark restrictions, redistribution limits and the rights-holder contact path.
