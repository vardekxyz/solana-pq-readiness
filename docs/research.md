# Reproduce a SolPQ result

Record the full repository commit and the index timestamp before comparing results. A project row identifies its own scanned commit. A compatibility receipt may refer to a different released package or dependency. Keep all three identities in the comparison.

| Question | Saved evidence | How to check it |
| --- | --- | --- |
| What did the scanner find? | [PQ](../data/scoreboard.json) and [Constellation](../data/constellation.json) | Run `python3 solpq.py report anza-xyz/agave` and repeat with `--index constellation`. Read the recorded revision, runtime status and coverage notes. |
| Can I reproduce the score? | [Lean rules](../verification/) and [scanner](../audit.py) | Follow the [verification instructions](../METHODS.md#verify-the-published-scores). Replay fetches pinned upstream source. |
| Which builds read the saved wires? | [Wires](../compat/wires.json), [results](../compat/results.json) and [boundary tests](../compat/boundaries.json) | Follow the [12 KiB procedure](../METHODS.md#test-the-12-kib-target). Record build, byte length, signer count and first failure. |
| How were transaction sizes modeled? | [Block replay](../replay/report.md) and [saved inputs](../replay/) | Keep observed wire bytes separate from modeled packing and fee changes. |
| Which network observations were saved? | [Edgenet lab](edgenet-lab.md), [validator captures](validator-captures.md) and [archived transaction IDs](../bench/edgenet-signatures.json) | Offline fixtures reproduce local behavior. The optional `python3 scripts/verify_snapshot.py` makes live RPC reads. |
| What changed between editions? | [Refresh log](../REFRESH.md), [published history](../data/score-history.json) and [coverage](../public/source-refresh.json) | Compare repository identity, scoring rules and scan dates before interpreting a delta. |

## Nominate a repository

If your project is missing from the [index](https://solpq.xyz/), [open a public nomination issue](https://github.com/vardekxyz/solana-pq-readiness/issues/new?title=Nominate%20owner%2Frepo&body=Public%20repository%20URL%3A%20%0A%0ASolana%20use%3A%20%0A%0APublic%20evidence%20links%3A%20). Replace `owner/repo` in the title and include the following details.

- The upstream public GitHub repository URL and the branch or release to review.
- What the project does on Solana and how it handles transactions, signatures or accounts.
- Public evidence such as a source permalink, release notes or documentation of mainnet use.

Maintainers review nominations manually. Filing an issue does not start a scan or guarantee inclusion. Leave out credentials, private code and local paths.

For an indexed project, [request a rescan](https://github.com/vardekxyz/solana-pq-readiness/issues/new?template=rescore.yml) after a change. To [report an incorrect score](https://github.com/vardekxyz/solana-pq-readiness/issues/new?title=Review%20a%20score), include the report URL, scanned commit, check name and source lines.

## Publication

Generate reports with `pnpm reports` after the [locked installation](../METHODS.md#research-tools-and-publication-inputs). For redistribution, verify the [versioned input bundle](web-export.md) against Git. Include [LICENSE](../LICENSE) and [NOTICE](../NOTICE). The bundle includes source and research inputs and should stay outside any public web root.

A rescan request does not change a published score until maintainers review the evidence and publish a new snapshot.
