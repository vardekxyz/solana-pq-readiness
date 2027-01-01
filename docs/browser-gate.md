# Browser review before merge

The public `site` job checks the nonce reader, TypeScript compilation and Edgenet fixtures. A green run covers only those checks. Full browser validation and independent review are mandatory before merge. Keep the decision and original evidence outside the candidate repository.

## Restrict updates on public staging

Before accepting changes, an administrator must verify the numeric repository ID and default branch, then configure and inspect two active [GitHub branch rulesets](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/creating-rulesets-for-a-repository) targeting `refs/heads/main`.

1. Retain the original signed commit, pull request, deletion and force-push protections with no bypass. Preserve existing review settings, stale review dismissal and required checks. Require current public `verify`, `payment` and `site` results from GitHub Actions and retain applicable downstream checks. Require an up-to-date base.
2. In a separate ruleset use [Restrict updates](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets). Allow only the designated release authority to bypass this second rule **for pull requests only**. Never exempt it from the first ruleset. Verify exclusive control of the eligible actor or team. A shared identity available to candidate writers or automation cannot enforce this separation.

Verify the effective rules and bypass lists by repository ID. Confirm direct pushes and unauthorized merges are denied and only the coordinator can merge a compliant PR. Disable unattended merge paths. Stop if protections are unavailable, custody is unclear or enforcement is unproven. GitHub restricts who can merge. The coordinator enforces the evidence requirement.

## Review the exact inputs

- Freeze the base and head. Record the repository IDs, full base, head and proposed integration commit IDs and trees, and the reviewed private revision and tree. The isolated operator must test the actual integration candidate. Verify its exported manifest digest, revision, complete file hashes and indexes against an independent export.
- An independent reviewer who did not prepare the change or run must inspect the original isolated run, provenance, logs and raw results directly. Compare every Playwright ID to the approved inventory (currently 1,200 unique passes across 107 specs). Check both widths (390 and 1440) for all 286 routes, three keyboard checks, 12 Edgenet cases, ten score editions and 12 archived transaction IDs. Inspect the history and Interop captures at 320, 390 and 1440 and any affected views. Reject gaps, retries, skips, failures, stale inputs or unexplained differences.
- Record the decision privately against that exact pair, manifest and run. The coordinator must obtain it directly from the reviewer. PR text, candidate files and public fixture results cannot supply approval.
- Immediately before merge, serialize updates, recheck authority, protections, required reviews, actual public runs and all recorded inputs, and guard the merge with the expected head SHA. Stop on any missing or changed evidence. Revalidate changed candidates. Verify the resulting signed main commit and tree before release. If the landed SHA differs, bind and validate that exact revision before publication.
