# Compare validator storage captures

Compare normal activity with replay, catch-up, snapshot restore or a controlled stress test on the same Linux validator. The comparison measures changes in block-device activity. It cannot isolate validator writes from other software, measure NAND wear or establish a causal effect of PQ adoption.

To see the output without touching a device, run `python3 scripts/validator_capture.py --fixture`. The built-in pair is synthetic.

## Record the shared settings once

Save the following example as `validator-capture-local.json`. Replace the client build, kernel, device roles and sampling settings with the actual configuration. Use a release such as `v2.1.0` or a full 40-character lowercase commit hash for the build.

```json
{
  "schemaVersion": 1,
  "client": {"name": "agave", "build": "v2.1.0"},
  "os": {"family": "Linux", "kernel": "6.8"},
  "storageTopology": {"ledger": "dedicated-block-device"},
  "sampling": {"intervalSeconds": 1, "samples": 300}
}
```

Topology keys must match the [collector](validator-io.md) roles exactly. Give dedicated devices their own roles. For a shared drive, use `"shared": "shared-logical-volume"`. If you supply operational counters or latency histograms, add an `adapter` object with the actual public exporter `id` and a pinned `revision` using the same version format as the client.

## Capture and compare

Collect two reports separately with identical settings. Record the first slot and the exclusive end slot of each run from validator telemetry. Both the UTC and slot ranges must be non-overlapping, with the baseline first. The initial reading counts as a sample, so 300 samples produce 299 intervals. Elapsed time must agree with the requested duration and UTC span within 1% or 10 ms, whichever is larger.

Set the four shell variables below to the observed slot boundaries. Pass `--attest` only after confirming the same host, drives, configuration and collection procedure were used for both runs. The tool checks consistency but cannot independently verify the operator’s statement.

```sh
python3 scripts/validator_capture.py create --attest \
  --metadata validator-capture-local.json --report validator-io-baseline.json \
  --workload baseline --slot-start "${BASE_START:?}" --slot-end "${BASE_END:?}" \
  --output validator-capture-baseline.json

python3 scripts/validator_capture.py create --attest \
  --metadata validator-capture-local.json --report validator-io-replay.json \
  --workload replay --slot-start "${REPLAY_START:?}" --slot-end "${REPLAY_END:?}" \
  --output validator-capture-replay.json

python3 scripts/validator_capture.py validator-capture-baseline.json validator-capture-replay.json
```

Other comparison workloads are `catchup`, `snapshot-restore` and `controlled-stress`. The command derives the evidence label from the report source. A fixture stays synthetic. Each new manifest is private to the owner and the command refuses to overwrite an existing file.

## Interpret the comparison

Each delta subtracts the baseline from the second run. Write rates are in decimal MB/s. Queue depth and busy time refer to the dedicated ledger device, and busy time changes are percentage points. A null delta means at least one measurement was unavailable.

Only share the generated comparison after review. Keep the profile, reports and manifests local. The example filenames are ignored by Git.
