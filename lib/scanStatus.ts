// Say whether a published row describes the commit that the latest full scan read.
// Pass the snapshot in. Importing it here would add the whole index to client bundles.
type Retained = { repo: string; observed_sha: string; held: string[] };
type Coverage = {
  heads_checked_at: string;
  unavailable: { repo: string }[];
  retained: Retained[];
  runtime?: { retest_due: string[] };
};

export type ScanStatus = {
  status: "current" | "retained" | "held" | "unavailable";
  observed_sha: string | null;
  checked_at: string;
  held_checks: string[];
  reader_retest_due: boolean;
};

// Null means that the snapshot came from a selective refresh without scan receipts.
export function scanStatus(
  row: { repo: string; head_sha: string },
  snapshot: object,
): ScanStatus | null {
  const { scan_coverage: coverage } = snapshot as { scan_coverage?: Coverage };
  if (!coverage) return null;
  const same = (r: { repo: string }) => r.repo === row.repo;
  const gone = coverage.unavailable.some(same);
  const retained = coverage.retained.find(same);
  return {
    status: gone
      ? "unavailable"
      : retained
        ? retained.held.length
          ? "held"
          : "retained"
        : "current",
    observed_sha: gone ? null : (retained?.observed_sha ?? row.head_sha),
    checked_at: coverage.heads_checked_at,
    held_checks: retained?.held ?? [],
    reader_retest_due: !!coverage.runtime?.retest_due.includes(row.repo),
  };
}

// Only a current row was read at its published commit on the snapshot date.
export function scanLine(sha: string, scan: ScanStatus | null, date: string) {
  if (!scan)
    return "Recorded commit " + sha + " · Index " + date + " · Scan freshness unknown";
  if (scan.status === "unavailable")
    return "Last verified source " + sha + " · Unavailable " + date;
  if (scan.status === "current") return "Scan " + sha + " · " + date;
  return "Recorded commit " + sha + " · Newer commit scanned " + date;
}

// The card prints the commit separately and has room for about 70 characters with the name.
export function scanCardLine(scan: ScanStatus | null, date: string) {
  if (!scan) return "Index " + date + " · Freshness unknown";
  if (scan.status === "unavailable") return "Last verified source · Index " + date;
  if (scan.status === "current") return "Scan " + date;
  return "Recorded commit · Index " + date;
}

// A head check dates the observation, never the older recorded commit.
export function scanPreview(
  row: { repo: string; head_sha: string; source_note?: string },
  snapshot: { audit_date: string },
) {
  const scan = scanStatus(row, snapshot);
  const sha = row.head_sha.slice(0, 8);
  if (!scan)
    return row.source_note
      ? "Last verified source " + sha + " · Scan freshness unknown"
      : scanLine(sha, null, snapshot.audit_date);
  const date = scan.checked_at.slice(0, 10);
  if (scan.status === "unavailable")
    return "Unavailable " + date + " · Last verified source " + sha;
  if (scan.status === "current") return "Scanned " + sha + " · " + date;
  const outcome = scan.status === "held" ? "Changes held for review" : "Same checks";
  return `Recorded ${sha} · Observed ${scan.observed_sha!.slice(0, 8)} on ${date} · ${outcome}`;
}
