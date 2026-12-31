# Research distribution provenance

This independent Git history starts with the research files from
`vardekxyz/solana-pq-readiness` commit
`14891dcb4d7118232ebac261217d9a6a2d728573` (tree
`8f9d56fc2068841a31bab0eb13ff974b1341b782`). GitHub verified the source
merge signature. The original history includes 849 commits authored under
0xNyk, nyk, Cursor Agent, dependabot[bot] and github-actions[bot].
The [MIT license](../../LICENSE) and [asset notices](../../NOTICE) apply.
The next original revision, `9ec037adf1caf8f992c47b1e1934f434b1229664`
(PR 395), changed only the browser workflow and a test patch. It changed
no research inputs. Site assets, browser tests and their patches stay outside
this distribution.

The original scanner pin was `aaf7caecd282021a539b38b194b0576486331a4d`.
The scanner and Vernam evidence are retained. The public workflow pins the
new root separately from the commit that publishes the workflow.
The browser revision `2e4a03cf7b37a48195f99aa2678037f6256b2043`
belongs to the old history. No browser checkout is needed to reproduce
the [research results](../research.md) or [verify a bundle](../web-export.md).

## Evidence crosswalk

### Edgenet feature observations

On 24 December 2026 the original roadmap reported the following feature
account readings. The last column in each saved row was Edgenet.

| Feature | Recorded Edgenet value |
| --- | --- |
| 8 KB V1 transactions (SIMD-0742) | Active |
| V2 transactions (SIMD-0759) | Active |

These are historical observations. The source recorded no raw account
responses with those rows. If the original repository becomes private,
readers without access cannot independently verify the source hash or
reconstruct the readings from this summary. This record makes no claim
about current activation.

Source file `lib/roadmap.ts`, lines 148 through 155 at
`47db1b1bed6f3378926d6c5b7516e397e5e74047`
SHA-256 `313c244a6a5bb8adcec5212e81c8372abb2631be128cb1891e0ac9641f78ccea`

### Other historical inputs

- The token holdout script and data retain the bytes from
  `80cfcfa3e18ad4da0d0e60f93bdbb96396f8d9d6`.
- The four validator-speed inputs in [benchmarks.json](../../data/benchmarks.json)
  retain the content hashes from `bcb9a2c6063dfa98a1bc1317f710f65e97b8432a`.
- Historical Pulse identifiers, project PR numbers and run identifiers
  refer to the original repository. They do not identify issues or runs
  with the same numbers here. Reproduction uses the saved data. Historical
  service logs may be unavailable.

## Historical records

The original repository has GitHub ID `1503729877`. Its name alone cannot
identify a historical issue or run. The research project uses a separate
Git history. In existing checkouts, save local work and inspect the remote
before fetching. Use a fresh clone for the new history.

| Earlier reference | Public evidence |
| --- | --- |
| Merged changes and project updates | [Curated PR records](../../data/project-updates.json) and [Pulse history](../../data/pulse-history.json) |
| SDK test runs | [Reviewed outcomes](../../data/reviewed-retest-history.json) and [wire inputs](../../compat/wires.json) |
| Past scores | [Score history](../../data/score-history.json) and [saved index](../../data/scoreboard.json) |
| Original scanner | [CLI](../../solpq.py) and [workflow with the new scanner pin](../../public/solpq.yml) |

These files preserve selected results. They cannot reconstruct missing
comments, original run logs or unrecorded measurements. Earlier issue 96
concerned the Nagesy7/qubitstead nomination. Issue 390 requested a wire-limit
review for the policy vault. PR 312 proposed a runtime probe. Those numbers
belong to the original repository. Cite the original repository ID and
number when [submitting follow-up evidence](../research.md#nominate-a-repository).
