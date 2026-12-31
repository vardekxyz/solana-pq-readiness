# Validator disk I/O collector

`scripts/validator_io.py` is a read-only Linux collector for anonymous block-device counters. It supports Infrastructure Lab reports from validators that choose to publish a sanitized aggregate. It does not discover devices, mounts, validator identities, RPC endpoints, paths, or credentials.

## Capture

Choose each block device explicitly and map it to one unique role. Do not provide a parent device and one of its partitions in the same capture. A collocated role should be reported as `shared`.

```sh
python3 scripts/validator_io.py \
  --device ledger=nvme0n1 \
  --device accounts=nvme1n1 \
  --device snapshots=nvme2n1 \
  --interval 1 --samples 300 > validator-io.json
```

The collector reads `/sys/block/<device>/stat`. Linux reports sectors in 512-byte units, regardless of a device's physical sector size. It uses elapsed monotonic time, so wall-clock changes do not distort rates. It returns an error when a counter decreases, a requested device cannot be read, roles or devices are duplicated, or a requested mapping contains a path separator.

For UI and integration tests on non-Linux hosts, use a deterministic sample without reading the host.

```sh
python3 scripts/validator_io.py --fixture > validator-io-fixture.json
```

## Optional operational counters

Pass the path to one atomically replaced current-counter document. An operator refreshes it near both capture boundaries. The collector reads it immediately before disk sampling and immediately after, then computes deltas. It does not scrape logs or guess storage-engine metrics.

```json
{
  "capturedAt": "2026-12-27T12:00:00Z",
  "logicalLedgerBytes": 2000,
  "ingestedBytes": 1800,
  "processedSlots": 12,
  "replaySlot": 4200012,
  "clusterSlot": 4200014,
  "histogramFormat": "disjoint",
  "writeLatencyHistogramMs": {"nvme0n1": {"1": 400, "5": 440}}
}
```

Use it with `--metrics /path/to/current.json`. The timestamp needs an explicit UTC offset and must fall within the smaller of two seconds or two percent of the expected capture duration at both boundaries. The timestamp must increase. Supported counters are `logicalLedgerBytes`, `ingestedBytes`, `processedSlots`, `replaySlot`, `clusterSlot`, `accountsCreated`, `accountsRead`, `accountsWritten`, `compactionReadBytes`, `compactionWriteBytes`, `stallSeconds`, `snapshotCreateSeconds`, `snapshotRestoreSeconds`, and `catchupSeconds`.

Counters must be finite and non-negative, appear in both boundary reads, and not decrease. `replaySlot` and `clusterSlot` are end gauges. `slotLag` is their end difference only when non-negative. `processedSlots` is an independent interval counter for throughput.

`bytesPerSlot` uses dedicated ledger-device writes divided by `processedSlots`. `writeAmplification` uses dedicated ledger writes divided by `logicalLedgerBytes`. `compactionAmplification` uses `compactionWriteBytes / ingestedBytes`. Missing inputs yield null. Compaction is measured at the storage engine. Neither ratio establishes NAND wear.

## What the report means

The report contains no device name or host detail. `physicality: block-device` means the data describes the selected Linux block-device layer. RAID, LVM, dm-crypt, cloud volumes, page cache, and controller behavior can make physical NAND writes different from these counters.

`queueDepth` is the kernel weighted I/O time divided by wall time. `busyPct` is the device I/O-time share and is capped at 100. Neither establishes saturation on its own.

`p95ReadMs`, `p99ReadMs`, `p95WriteMs`, and `p99WriteMs` are percentiles across interval mean service times. `p95OperationWriteMs` and `p99OperationWriteMs` are emitted only for matching cumulative disjoint histogram buckets supplied at both boundaries. Counts increase over time within each bucket. The example records 400 writes taking at most 1 ms and 440 taking more than 1 ms and at most 5 ms. Include a final bucket that covers all remaining writes. Convert cumulative-by-boundary exporters to disjoint buckets first. Percentile values are bucket upper bounds. The device name in the private sidecar is never published.

SolPQ's LaserStream studies model transaction and ledger-entry bytes. They do not measure disk I/O. Any Infrastructure Lab view must retain that distinction and label modeled logical bytes separately from measurements collected by this tool.

## Compare two runs

Use the [paired capture protocol](validator-captures.md) to compare a baseline with a replay, catch-up, snapshot restore or controlled stress run on the same hardware. Run `python3 scripts/validator_capture.py --fixture` for a synthetic example.
