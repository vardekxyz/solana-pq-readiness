import { evidencePath, type EvidenceHead } from "./evidence";
import { origin, reportPath } from "./site";
import type { ScanStatus } from "./scanStatus";

type PublishedRow = EvidenceHead & {
  score: number;
  max_score?: number;
  source_only?: boolean;
  source_note?: string;
  runtime_status?: string;
  no_reader?: unknown;
  library_test?: { passed: number };
};

export function reportLinks(row: EvidenceHead) {
  const path = reportPath(row.repo);
  return {
    report: origin + path,
    json: origin + path.slice(0, -1) + ".json",
    badge: origin + "/badge/" + row.repo.toLowerCase() + ".svg",
    evidence: origin + evidencePath(row),
  };
}

export function publicReport(
  row: PublishedRow,
  generated_at: string,
  scan: ScanStatus | null = null,
) {
  return {
    schemaVersion: 1,
    generated_at,
    repo: row.repo,
    head_sha: row.head_sha,
    score: row.score,
    max_score: row.max_score ?? 100,
    track: row.source_only ? 2 : 1,
    source_only: !!row.source_only,
    source_note: row.source_note ?? null,
    runtime_status: row.runtime_status ?? null,
    no_reader: !!row.no_reader,
    library_passed: row.library_test?.passed ?? null,
    scan,
    links: reportLinks(row),
  };
}

function xml(text: string) {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&apos;");
}

export function reportBadge(report: ReturnType<typeof publicReport>) {
  const scope = report.source_only ? "source only"
    : report.no_reader ? "no reader"
    : report.library_passed === 0 ? "library failed"
    : !report.runtime_status ? "V2 unavailable"
    : "V2 " + report.runtime_status.toLowerCase();
  const value = `${report.score}/${report.max_score} · ${scope}${report.source_note ? " · last verified" : ""}`;
  const width = 64 + value.length * 7;
  const title = xml(`${report.repo} · SolPQ track ${report.track} · ${value}`);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="22" role="img" aria-label="${title}">
<title>${title}</title>
<rect width="100%" height="22" rx="4" fill="#16443d"/>
<path fill="#292f36" d="M4 0H54V22H4Q0 22 0 18V4Q0 0 4 0"/>
<g fill="#fff" font-family="monospace" font-size="11" text-anchor="middle">
<text x="27" y="15">SolPQ</text>
<text x="${(width + 54) / 2}" y="15">${xml(value)}</text>
</g></svg>`;
}
