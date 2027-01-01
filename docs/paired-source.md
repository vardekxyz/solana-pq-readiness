# Paired source observations

Orca at 09:00 Europe/Berlin is the only timer. One coordinator owns one persistent directory per Berlin date. Never dispatch from the web UI, rerun a job, run the legacy rescan in parallel or fall back to a second local scan. A missing directory, an unknown dispatch outcome or a changed main requires reconciliation first.

## Runner and timer handoff

The dispatch-only workflow uses standard GitHub-hosted x64 `ubuntu-26.04`, matching the inert verification job. The sandbox sets `LEAN_NUM_THREADS=1` and `LEAN_STACK_SIZE_KB=262144` (256 MiB requested stack). The task pool setting does not cap total process threads. Existing sandbox ceilings still apply. The reviewed workflow SHA-256 is `68b9c2eafd3357cb72da20a8e11e0fff8729b66bd37293c571d98c1dd0e2289c`. The controller requires both its built-in pin and an independently supplied digest.

Keep dispatch held until the signed merged main passes checks. Before a separately approved size-one pilot, reconcile any outstanding request against its original main and run. The January 1 failed attempt (53116177400) belongs to the old main. Preserve its request and evidence. Only the January 1 sequence-zero request `4e11686a0935e3f022f5983db36ee9d1f80a2f8fdccc84bb1076899736a4eb9f` may cross main revisions. Its authenticated failure checkpoint (SHA-256 `a3c38a8a97f1e083238e46703398a8e49d466b40098d3b683df8f71ce8ed6293`) contains zero rows. The controller requires both files, the pinned manifest and a target containing signed merge `8005e79f7bbb908c49348cc27dd9d30d37e285de`. The failed run consumes sequence zero only. The project remains pending for a separately approved sequence-one pilot. Any other main change requires separate reconciliation.

After a successful pilot and separate approval, update only the existing 09:00 Europe/Berlin Orca task to invoke the reviewed paired controller from the verified signed main with that SHA and workflow digest. Retain the date-specific manifest, ledger and fresh cost review. Resume the remaining pins only. Do not add a timer or invoke the legacy scan.

## Before admission

* Review the exact merged tree and independently record the full signed main SHA and SHA-256 of `.github/workflows/paired-source.yml`. Use a clean checkout at that SHA. Confirm that the public standard runner is [free](https://docs.github.com/en/billing/concepts/product-billing/github-actions), no larger runner or auxiliary paid integration can trigger, and no caching, uploads or package storage are enabled. Stop if uncertain. Record this review and supply its Berlin date as FREE_ON. Never automate this assertion or rely on quota. Check PR workflows separately before opening a PR.
* Use the authenticated owner 0xNyk (93952610) directly on github.com. The coordinator checks the public repository (1520028565), protected main, valid signature, workflow hash, identity and other runs before dispatch. Only first attempts qualify. The job checks both actor IDs against live metadata before checkout. No credentials enter the parser.
* Freeze one reviewed resolution per union identity. In D keep coverage.csv (repo, tip, observed_at), revisions.json in the scan_coverage format, and rows/OWNER__REPO.json for confirmed unavailable or already verified pairs only. Include SHA-256 checksums in SHA256SUMS with two spaces before each relative path. Pin this manifest independently as MANIFEST. Keep originals immutable, including their observation times. Use a separate ledger for requests and checkpoints in D. Back it up after collection. Do not copy yesterday's receipts into a new resolution.
* For DAY=2027-01-01 use the retained directory and MANIFEST=80a67c4fe7ac28e7cd5aa51b6d5a877c268ff7a9d419920cf6855ee6500b164b. Preserve all 267 lookups, 66 reviewed pairs and four unavailable. Expect 197 pending including readable archives. Do not repeat lookups or refresh the original manifest.

## Pilot after separate approval

Use Python 3.11+ from the reviewed checkout. Set D, DAY, SHA, MANIFEST, WORKFLOW_HASH and FREE_ON as above. Plan is offline.

```sh
python3 -B -m scripts.paired_control plan "$D" "$DAY" "$SHA" "$MANIFEST"
python3 -B -m scripts.paired_control dispatch "$D" "$DAY" "$SHA" "$MANIFEST" "$WORKFLOW_HASH" --free-on "$FREE_ON" --size 1
```

Record the printed REQUEST path and the run ID for its exact paired- digest title. Wait for completion without polling. Read the log promptly, before expiry.

```sh
python3 -B -m scripts.paired_control collect "$REQUEST" "$RUN_ID"
python3 -B -m scripts.paired_control plan "$D" "$DAY" "$SHA" "$MANIFEST"
```

For the retained day the pilot should take only 0dotxyz/marginfi-v2 at a0b0805315605651c8480d43442f68a1e56f20dd and leave 196. Verify the run SHA, actor IDs, one download, isolation, two source digests, matcher inputs and points against retained evidence where pins match. Hold unexplained differences including archive omissions, LFS or sparse path mismatches. Confirm no writes, storage or paid usage before approval for larger serial batches (at most 16). Stop on timeout, bounds failure, missing evidence or rate limit. Keep the actual UTC scan time even if recovery occurs another day.

SOLPQ1 records contain an ordered index, UTC time and only bounded counts, digests, fixed matcher facts and point vectors. Each hash binds the previous hash starting from the canonical request. The trailer binds the final count. Integrity depends on authenticated run metadata and trusted local custody. Missing or malformed success logs cannot close a batch. For failed or timed-out runs, inspect the failure before continuing. Only a verified contiguous prefix can be reused. An empty failed prefix advances the attempt sequence only. Never delete an unanswered request to bypass a stop. Resolve ambiguous dispatches against run history and preserve evidence before manual repair.

## Reconciliation and rollback

After plan returns an empty list, run the read-only gate with the pinned Lean toolchain under normal capacity admission.

```sh
python3 -B -m scripts.paired_control reconcile "$D" "$DAY" "$SHA" "$MANIFEST"
```

Require both verdict checks and full coverage. Compact projections are comparison inputs only. They omit file evidence, Git object checks and reader annotations. Keep dependency and library pins on hold until separately verified. No RPC, retest, deployment or new runtime credit follows from these observations. Keep Swig and Invent held for reader review, retain the OKX failure only on its tested version, and preserve issue 2 and archived PR 312 pending independent same-revision evidence. Keep unavailable, stale and unresolved rows at their verified pins and dates. Preserve reviewed notes and runtime timestamps.

For a separate candidate, use the existing full publication guards, archive Pulse first, sync the baseline, verify the real scan window, scores, notes, coverage, snapshot and export parity, then independently review the exact tree before signing. Never install projections as snapshot rows. To roll back, stop dispatches, retain requests and logs, leave the last verified feeds intact and separately review a revert of this workflow and its helpers. No schedule or permissions change is needed.
