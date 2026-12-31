# Edgenet lab

Use the lab to check saved Solana transaction fixtures and model wire sizes. The default run is offline after dependencies are installed. It never uses a wallet, contacts a validator or requests funds. Nothing in this lab changes the index, publishes results or establishes mainnet readiness.

## Run offline

From a reviewed checkout, use Node 22, pnpm 9 and Python 3.11 or newer. Install the locked dependencies first. The installation commands may need registry access.

```sh
pnpm install --frozen-lockfile --ignore-scripts
npm ci --ignore-scripts --prefix compat/js
pnpm -s edgenet:lab ../edgenet-results
(cd ../edgenet-results && shasum -a 256 -c SHA256SUMS)
```

Choose a new private directory outside the checkout. Record the Git revision and tool versions alongside it. Treat a missing or invalid checksum manifest as an incomplete run. Logs contain local diagnostics and timings and will vary across machines.

- `tests.log` covers the simulated RPC flow, signature controls, five signer arrangements, 80 application shapes, synthetic nonce lifetimes, the adoption model and mocked Linux capture. Mock responses exercise the code paths only. The saved wires used as test doubles do not identify the transactions in the current reference block.
- `boundaries.log` compares signed boundary outcomes with the saved profile. `payment.log` checks the saved payment with the locked Kit reader.
- `adoption.json` models nested shares of a saved mainnet non-vote sample. The report records its input hashes and how rows are selected. Selected transactions use 3,734 bytes per signer plus the recorded message length. The 100% scenario must match the saved study. The 12 KiB limit is an offline model. Fitting a byte budget cannot establish execution or validator acceptance.

For a separate Rust cross-check with a reviewed, populated Cargo cache, use `cargo run --locked --offline --manifest-path compat/edgenet/Cargo.toml` and repeat with `-- --payment`. This checks the pinned source reader. It does not identify a released or deployed validator build. The separate `pnpm -s nonce:reader --check` command fetches pinned source unless given a local source directory.

## Optional public RPC comparison

Only run with permission to query public Edgenet. This mode repeats the offline suite before making network requests.

```sh
EDGENET_SAMPLES=1 pnpm -s edgenet:lab ../edgenet-rpc --rpc
```

The current probe checks the pinned genesis and historical finalized slot 1,513,253. If the network resets, review the new genesis and find new finalized receipts before changing those checks. The lab reads 1–12 latest finalized blocks with a 30-second pause between samples. A repeated slot is possible. Empty blocks give no evidence of V2 support.

`receipts.json` records lookup and status comparisons. `lab.json` compares base64, JSON and parsed JSON, checks a negative signature control and records RPC timings including transport and response download. JSON sizes are decoded body bytes. Original signed transactions retain their lifetimes. Replacing a blockhash skips signature verification and tests current state. Synthetic nonce controls do not measure a real nonce advance. Simulations never submit a benchmark transaction.

## Separate faucet experiment

The lab never invokes this command. Only use it with explicit permission for two public Edgenet faucet transactions. It requests 0.01 test SOL for each of two fresh in-memory payers. Never transfer real funds. Run once and inspect the private output before considering another run.

```sh
(umask 077; set -C; pnpm -s edgenet:funded --request-test-sol > ../funded.jsonl)
```

Require the final finished record and a failed signature control. A balance observation does not establish finality. The five zero-lamport self-transfer cases cover Ed25519, ML-DSA-44, two PQ signers and both mixed orders. Extra signers sign the wire without testing program multisig authorization. Padded transfers cover 8,191–8,193 bytes. The 80 application shapes replace signers and depend on deployed programs and accounts. Keep RPC refusals, missing programs, execution errors and simulation successes separate.

## Optional validator capture

Use an already running, non-voting Linux Edgenet validator with private loopback HTTP RPC on port 8899. Confirm the three mount mappings first. The observer reads Linux block counters and compares processed slots. It never formats disks or starts a validator.

```sh
python3 scripts/edgenet_observe.py --device ledger=nvme0n1 \
  --device accounts=nvme1n1 --device snapshots=nvme2n1 \
  --interval 1 --samples 301 --output ../edgenet-observation.json
```

Keep the report private. The nominal capture is 60–900 seconds. A public slot can lag a local reading, so the observer leaves negative differences unset. Preserve build, topology and phase markers separately. Capture restore and catch-up from validator logs when local RPC is unavailable. Follow the [paired protocol](validator-captures.md) for controlled comparisons. Do not extrapolate public Edgenet traffic to mainnet disk wear.
