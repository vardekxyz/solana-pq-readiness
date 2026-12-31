import type { IndexKind } from "./audit";

export type EvidenceHead = { repo: string; head_sha: string };

export function evidenceFile(row: EvidenceHead) {
  // GitHub owner and repository names cannot contain "~".
  return row.head_sha + "." + row.repo.replace("/", "~") + ".json";
}

export function evidencePath(row: EvidenceHead, kind: IndexKind = "pq") {
  const prefix = kind === "constellation" ? "/constellation" : "";
  return prefix + "/evidence/" + evidenceFile(row);
}
