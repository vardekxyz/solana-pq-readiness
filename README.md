# SolPQ Research for Solana

Can a Solana wallet read a version 2 transaction? What happens when a signature pushes it past 8 KiB? SolPQ tracks how validators, wallets, SDKs and programs handle the changes proposed for post-quantum signatures.

[Browse the index](https://solpq.xyz/) · [Read the Agave report](https://solpq.xyz/repositories/anza-xyz/agave/) · [Compare SDK releases](https://solpq.xyz/interop/) · [Explore transaction sizes](https://solpq.xyz/transactions/)

This repository starts a new Git history at the original project address. For older citations and submissions, see the [historical records](docs/provenance/README.md#historical-records).

## Current snapshot

Both indexes cover **267 repositories** as of 31 December 2026 at 22:56 UTC. The [post-quantum index](data/scoreboard.json) records source checks and reader tests. The [Constellation index](data/constellation.json) tracks how code handles fees, compute limits and confirmation under multiple proposers. The [live feed](https://solpq.xyz/data.json) may reflect a different revision.

Of the 267 entries, 3 passed all four valid V2 fixtures, 1 passed partially, 50 failed and 213 were untested. Each result applies to the recorded build. A reader can decode a transaction that a validator would reject.

## Reproduce a report

From a checkout with Git and Python 3.11 or newer, read either saved index offline.

```sh
git rev-parse HEAD
python3 solpq.py report anza-xyz/agave
python3 solpq.py report anza-xyz/agave --index constellation
```

Record the checkout revision, the index timestamp and the project's scanned commit. To check a local change, run `python3 solpq.py check ../agave --repo anza-xyz/agave --base HEAD` with a full Agave checkout in the adjacent directory.

| Question | Evidence | Method |
| --- | --- | --- |
| Source checks and scoring | [Scanner](audit.py) and [Lean proofs](verification/) | [Replay the verdicts](METHODS.md#verify-the-published-scores) |
| Reader compatibility by build | [Wire fixtures](compat/wires.json) and [results](compat/results.json) | [Test the size limits](METHODS.md#test-the-12-kib-target) |
| Block capacity with larger signatures | [Block replay](replay/report.md) | [Inputs and assumptions](docs/research.md) |

## What a score means

For transaction readers, source checks account for up to 50 points. The rest depend on runtime evidence. Programs and tools can earn all 100 points from source checks alone. A passing check can mean the scanner found no matching pattern. Read the [scoring rules](METHODS.md#how-readiness-is-scored) and the evidence before comparing projects across tracks.

The 12 KiB tests model a proposed limit. Offline results cannot establish network activation, validator acceptance or successful execution.

## Contribute evidence

- [Nominate a repository](docs/research.md#nominate-a-repository) with its public URL, Solana use case and supporting evidence.
- [Request a rescan](https://github.com/vardekxyz/solana-pq-readiness/issues/new?template=rescore.yml) after a change to an indexed project.
- [Report an incorrect result](https://github.com/vardekxyz/solana-pq-readiness/issues/new?title=Review%20a%20score) with the report URL, commit, check and relevant source lines.
- [Submit a reader or probe](METHODS.md#submit-a-v2-reader-or-probe) with a pinned build and reproducible test.

Issues are public. Keep credentials, private code and local paths out of submissions. Maintainers review changes before publishing a new snapshot.

### Recover a rescan snapshot

Use the [recovery procedure](METHODS.md#recover-a-rescan-snapshot) to compare a proposed refresh with its recorded base. The [export guide](docs/web-export.md) explains how to verify the publication inputs against a commit.

## Maintainer guides

### Verify the published scores

[Replay a pinned source scan and check the scoring rules](METHODS.md#verify-the-published-scores).

### Test the 12 KiB target

[Run the boundary fixtures](METHODS.md#test-the-12-kib-target) and compare the first failing step.

### Edgenet validator compatibility

[Inspect finalized transaction evidence](METHODS.md#edgenet-validator-compatibility) separately from offline decoding.

### Data and reports

[Refresh the indexes and generate local reports](METHODS.md#data-and-reports).

## License and credit

The [MIT License](LICENSE) covers first-party code and documentation. This edition carries forward the work of the [original SolPQ contributors](docs/provenance/README.md). See [NOTICE](NOTICE) for asset attribution and trademark restrictions.
