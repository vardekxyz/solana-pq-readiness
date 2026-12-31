# SolPQ review rules

## Evidence and scores

- Check every claim against the exact repository, revision, package version, fixture and observation date. Flag stale or partial evidence presented as current or complete. Missing inputs remain unknown.
- Keep source signals, tested source builds, stable releases and application behavior separate. Exclude unreleased branches and pull requests from published scores. A dependency pass does not establish an application pass.
- Require matching Python and Lean verdicts and consistent scores, denominators, ranks and dates across the site, feeds and CLI. Check changes to snapshot and fixture generators even when generated output is excluded from automatic review.
- Distinguish decoding, round trips, signature checks, signing, submission and confirmation. Keep modeled capacity, Edgenet observations and mainnet evidence separate.

## Reproducibility

- Require identical results with cold and warm caches on the same inputs. Cache downloads only in CI verification jobs. Always run locked installs, fixture comparisons, privacy checks and full verification.
- For scanner caches, require equivalent policy, repository scope and exact input revisions. Invalidate changed inputs and retry incomplete reads. Preserve pagination, branch aliases and explicit partial coverage.

## Independence

- Preserve SolPQ's independent assessment and factual tone. Ownership, funding and infrastructure providers must not affect grades or imply endorsement.
- Keep attribution and disclosure intact. Flag private labels, credentials, local paths and raw operator logs in published output.
