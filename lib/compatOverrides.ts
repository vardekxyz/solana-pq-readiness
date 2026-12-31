import untested from "../compat/untested.json";
import caps from "../compat/kib12-caps.json";

export type UntestedEntry = {
  commit: string;
  reason: string;
  label: string;
  library?: { package: string; version: string; uses: string };
};

type Override = { commit: string; why?: string } & Partial<UntestedEntry>;

export function indexOverrides<T extends Override>(
  rows: Record<string, T>,
  kind: "untested" | "kib12-caps",
) {
  const index = new Map<string, T>();
  const text = (value: unknown) =>
    typeof value === "string" && /[^\p{White_Space}\u001c-\u001f\uFEFF]/u.test(value);
  if (!rows || typeof rows !== "object" || Array.isArray(rows))
    throw Error("Invalid " + kind + " inventory");
  for (const [repo, row] of Object.entries(rows)) {
    const key = repo.toLowerCase();
    if (
      !/^[\w-]+\/[\w.-]+$/.test(repo) ||
      index.has(key) ||
      typeof row?.commit !== "string" ||
      !/^[a-f0-9]{40}$/.test(row.commit) ||
      (kind === "kib12-caps"
        ? !text(row.why)
        : !text(row.reason) ||
          !text(row.label) ||
          ("library" in row &&
            (!text(row.library?.package) ||
              !text(row.library?.version) ||
              !text(row.library?.uses))))
    )
      throw Error("Invalid " + kind + " pin for " + repo);
    index.set(key, row);
  }
  return index;
}

export const untestedPins = indexOverrides<UntestedEntry>(untested, "untested");
export const capPins = indexOverrides(caps, "kib12-caps");

export function pinnedEntry<T extends { commit: string }>(
  pins: ReadonlyMap<string, T>,
  row: { repo: string; head_sha: string },
) {
  const entry = pins.get(row.repo.toLowerCase());
  return entry?.commit === row.head_sha ? entry : undefined;
}
