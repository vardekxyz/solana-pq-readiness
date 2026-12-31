# SolPQ Infrastructure Lab operator runbook

## Decide what to rent

For a first disk run, request Ubuntu 24.04 on bare metal, a separate OS volume and at least one independently mounted NVMe. Ask for a normal user with sudo for package installation. Keep the data drives out of the OS RAID. The runner never partitions, formats, mounts or chooses a drive.

| Question | Required before starting | Evidence |
| --- | --- | --- |
| How does one drive handle direct I/O? | Dedicated scratch directory | fio bandwidth, IOPS and p95/p99 completion latency |
| What changes at equal record count? | Same drive, 8 and 12 KiB records | Synthetic writes only |
| How fast are signature checks and shredding? | Clean Git checkout, compiler, Rust pin and network for dependencies | Three runs of the [experimental Agave benchmark](../bench/README.md) |
| What does ledger replay write? | Two independent data drives, matching ledger tool and [disposable inputs](bench-agave.md) | Elapsed time, final bank slot and device activity |
| Does the validator catch up? | Already running non-voting validator and [metrics exporter](validator-io.md) | Start/end lag, slot throughput and supplied counters |

For an hour, prioritize storage. A cold CPU build and staged replay can exceed that window. Arrange the data transfer, matching build and room for expanded accounts before paying for replay time. A snapshot alone cannot supply subsequent blocks. A live catch-up experiment requires its own setup.

## Rehearse locally

Use Python 3.11 or later from the repository root. The following commands need no server. The first prints selected phases without checking hardware. The second writes a synthetic report in a new directory. Neither starts a workload.

```sh
python3 scripts/validator_bench.py plan --scratch /mnt/data/scratch --full --cpu
python3 scripts/validator_bench.py rehearse --output "$HOME/solpq-rehearsal"
python3 -m unittest tests.test_validator_bench tests.test_bench_storage tests.test_bench_cpu tests.test_bench_agave
```

Open `fixture-io.json` in the [local report viewer](https://solpq.xyz/research/infrastructure/). Never submit it as a measurement.

## Start on the host

Use a clean checkout at the reviewed Git revision. Record `git rev-parse HEAD` with private notes about drive models, firmware, filesystem, mount options and any competing activity. Run the package helper once. Its choices are `storage`, `cpu` and `both`. Only package installation uses sudo. The CPU option installs the pinned Rust toolchain for the current user.

```sh
bash scripts/prepare_validator_bench.sh storage
lsblk -o NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS
findmnt --mountpoint /mnt/data
```

Replace the example mount with the verified, writable, idle volume. Stop if it is missing or contains a live validator. Use a new private subdirectory, never a device path. Keep outputs on the OS disk outside the checkout.

```sh
mkdir -m 700 /mnt/data/scratch
python3 scripts/validator_bench.py check --scratch /mnt/data/scratch
python3 scripts/validator_bench.py run --scratch /mnt/data/scratch --output "$HOME/solpq-smoke"
python3 scripts/validator_bench.py run --scratch /mnt/data/scratch --full --output "$HOME/solpq-storage"
```

Each run checks all requested phases first. A failed phase stops the run and preserves earlier results. Choose a fresh output directory for each attempt. A single automated run can combine `--scratch ... --full --cpu --replay ... --accounts ...` with three distinct data drives. With two data drives, run storage separately before staging replay. For CPU alone after package setup, run the following.

```sh
python3 scripts/validator_bench.py run --cpu --output "$HOME/solpq-cpu"
```

The CPU build uses one Cargo job. Timed verification exercises multiple thread counts. The CPU phase has a 90-minute timeout and the replay phase has a two-hour timeout. These limits do not stop billing or release the server.

## Interpret storage measurements

| Profile | Baseline per job | Records per size | Repetitions | Total requested writes |
| --- | ---: | ---: | ---: | ---: |
| Smoke | 64 MiB | 2,048 | 1 | 168 MiB |
| Full | 512 MiB | 16,384 | 3 | 4,032 MiB |

Each repetition runs 1 MiB sequential write/read, 4 KiB random write/read and equal-count 8/12 KiB sequential writes. The order of the last pair alternates. The initial sequential write fills the file. The runner uses one synchronous direct I/O job at queue depth one with a five-minute timeout per job. It removes its own temporary file and directory. See the [fio options](https://fio.readthedocs.io/en/latest/fio_doc.html) for percentile and byte accounting.

Use these short runs to compare latency under a fixed workload. They cannot establish peak IOPS, sustained endurance, RocksDB amplification or the effect of PQ adoption on a validator. Linux counters include other device activity and filesystem overhead. Their interval percentiles and fio operation percentiles have different meanings.

## Observe a running validator separately

Use the actual whole-device names. Omit `--metrics` for disk counters alone. The operator supplies an atomically refreshed sidecar at both boundaries for account, compaction, snapshot, catch-up and slot metrics. Missing counters remain unknown. Never benchmark scratch files alongside the validator.

```sh
python3 scripts/validator_bench.py run --observe 900 \
  --device ledger=nvme1n1 --device accounts=nvme2n1 \
  --metrics /run/solpq/current.json --output "$HOME/solpq-observe"
```

Optional `--hourly` prorates a supplied rate over the measured interval in the same currency. For a single drive only, `--tbw` divides its rated decimal terabytes written by the observed host writes per day. This assumes a constant load starting at zero wear. It cannot predict failure or remaining SSD life. Keep cost scenarios private.

## Retrieve before teardown

Copy each new output directory to private storage. Verify the SHA-256 of each `*-io.json` against its entry in `summary.json` and check every requested phase completed. Load individual I/O files into the viewer. Keep console logs, build outputs, paths, provider details and raw sidecars private. No upload happens automatically. For a public comparison, follow the [paired capture protocol](validator-captures.md) and review the aggregates before release. Confirm the local copies before releasing the host through the provider.
