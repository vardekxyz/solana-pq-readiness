import prior from "../data/reviewed-retest-history.json";
import current from "../data/reviewed-retests.json";
import { reviewedBuild } from "./reviewed";
import { createHash } from "node:crypto";

type RecordRow = Parameters<typeof reviewedBuild>[0];
const records = new Map<string, RecordRow>();
for (const row of [...prior, ...current] as RecordRow[]) {
  records.set([row.sdk, row.version, row.runId, row.testedAt].join("/"), row);
}

export function fingerprint(outcomes: RecordRow["outcomes"]) {
  return createHash("sha256")
    .update(
      outcomes
        .map((o) => [o.transaction, o.format, o.result].join("/"))
        .sort()
        .join("\n"),
    )
    .digest("hex");
}
export const sdkHistory = Array.from(records.values(), (row) => {
  const { sdk, version, run, runId, controls, v2, testedAt, outcomes, commit } =
    reviewedBuild(row);
  return { sdk, version, run, runId, controls, v2, testedAt, outcomes, commit };
}).sort((a, b) => Date.parse(b.testedAt) - Date.parse(a.testedAt));

type Observation = Pick<
  RecordRow,
  "sdk" | "version" | "testedAt" | "runId" | "outcomes"
>;
export function unchangedRun(group: Observation[], history: Observation[]) {
  const first = group[0];
  // Newer partial replays can supersede only some versions of an older run.
  // Compare the original coverage even when fewer rows remain on the timeline.
  const recorded = history.filter(
    (row) => row.sdk === first.sdk && row.runId === first.runId,
  );
  // History is newest first. Current rows take priority over older attempts.
  const byVersion = new Map<string, Observation>();
  for (const row of [...group, ...recorded]) {
    if (!byVersion.has(row.version)) byVersion.set(row.version, row);
  }
  const batch = [...byVersion.values()];
  const older = history.filter(
    (old) =>
      old.sdk === first.sdk &&
      old.runId !== first.runId &&
      Date.parse(old.testedAt) < Date.parse(first.testedAt),
  );
  const previous = older.filter((old) => old.runId === older[0]?.runId);
  const signature = (rows: Observation[]) =>
    rows
      .map((r) => r.version + "/" + fingerprint(r.outcomes))
      .sort()
      .join("\n");
  return (
    previous.length === batch.length && signature(previous) === signature(batch)
  );
}
