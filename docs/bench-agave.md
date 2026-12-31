# Offline Agave replay benchmark

This benchmark measures one offline replay of operator-staged data. It does not
download snapshots, make RPC calls, start a validator, or publish paths or logs.
It is a storage and replay measurement, not evidence of mainnet performance.

Use the exact Agave build that produced the staged data. Create two otherwise
empty, private, disposable directories on the storage volumes under test. Put a
file named `.solpq-bench-disposable` containing exactly `solpq-infra-lab-v1` and
a trailing newline in each directory. The runner rejects symlinks, nested mounts,
and hardlinked input files. The replay directory needs this layout.

```text
replay/
  .solpq-bench-disposable
  ledger/
  snapshots/
accounts/
  .solpq-bench-disposable
  work/                   # initially empty, modified by Agave
```

Copy trusted, compatible `ledger/` and `snapshots/` data into `replay/`. The
ledger must contain `genesis.bin` and `rocksdb/CURRENT`, and snapshots must
include one full archive. Never
point the command at a live validator directory. The tool refuses directories
without the marker, a missing layout, a missing ledger tool, or timeouts outside
1 second through 8 hours.

The parent Infrastructure Lab runner calls this helper after mount and device
preflight. It has no standalone command, which keeps the paired device telemetry
and public aggregate validation together. The helper uses Agave's compact JSON
output and `--print-bank-hash`, then accepts a run only when the final JSON
contains a slot. It streams stderr without retaining it and returns only elapsed
duration, a numeric tool version, and the final slot. Keep raw logs and staged
inputs private. Use the paired validator capture protocol for device telemetry.

Run both commands from a reviewed checkout after staging. Replace the example paths with private directories on separate data drives. The check inspects the installed [ledger tool](https://github.com/anza-xyz/agave/blob/master/ledger-tool/src/main.rs) for the required flags. Compatibility with the actual dataset is established only during the run.

```sh
python3 scripts/validator_bench.py check --replay /mnt/data/replay --accounts /mnt/state/accounts
python3 scripts/validator_bench.py run --replay /mnt/data/replay --accounts /mnt/state/accounts --output "$HOME/solpq-replay"
```

Recreate the disposable inputs from the original trusted copy before repeating. The elapsed time includes loading and verification. A final bank slot alone cannot establish the count of slots replayed or time spent restoring. Collect those counters separately during [observation](validator-bench.md#observe-a-running-validator-separately).
