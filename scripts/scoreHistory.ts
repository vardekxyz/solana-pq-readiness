// From a full checkout, after reviewing the signatures of the new main commits:
// git fetch origin main
// node --experimental-strip-types scripts/scoreHistory.ts --write origin/main
// Review the resulting data/score-history.json. Never pin a PR or synthetic merge.
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const start = "204f41cd961274a0b418c3d66edfeca2f51cb0b5";
const scoreboard = "data/scoreboard.json";
const keys = ["off_curve", "wire_limit", "crypto_assumptions", "txv2_config", "sdk_readiness"];

function git(...args: string[]) {
  return execFileSync("git", args, {
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  }).trim();
}

// rescan selects rows to publish and can hold a changed check. The size
// rules and scan coverage affect that decision and its recorded provenance.
const inputs = [
  "audit.py", "verification", "compat", "scripts/rescan.py",
  "scripts/scan_coverage.py", "data/size-rules.json", ".github/workflows/rescan.yml",
];

// audit.py extracts the source checks. verification/runtime.py awards points
// and caps using compat fixtures, probes and overrides. Prefer a false break
// to equating two methods. The standalone Squads research model reads only
// its own study and is not part of the scanner or the runtime suite.
export function affectsScoring(paths: string[]) {
  return paths.some((path) => path !== "compat/js/squads-workflow.mjs" &&
    inputs.some((root) => path === root || path.startsWith(root + "/")));
}

type Snapshot = {
  generated_at: string;
  total_repos: number;
  repos: {
    repo: string;
    source_only?: boolean;
    score: number;
    max_score?: number;
    checks: Record<string, { points: number }>;
  }[];
};

export function projectHistory(ref: string) {
  const end = git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}");
  const commits = git(
    "log", "--first-parent", "--reverse", "--format=%H",
    start + "^.." + end, "--", scoreboard,
  ).split("\n");
  if (commits[0] !== start) throw Error("Need full main history from #140");

  // Overwrite a timestamp only with its last first-parent publication.
  const editions = new Map<string, { commit: string; roster: Map<string, number[]> }>();
  for (const commit of commits) {
    const data: Snapshot = JSON.parse(git("show", commit + ":" + scoreboard));
    const roster = new Map<string, number[]>();
    for (const row of data.repos) {
      const points = keys.map((key) => row.checks[key].points);
      if (roster.has(row.repo) || (row.max_score ?? 100) !== 100 ||
          !Number.isInteger(row.score) || row.score < 0 || row.score > 100 ||
          points.some((value) => ![0, 10, 20].includes(value)))
        throw Error("Review score schema at " + commit + " for " + row.repo);
      roster.set(row.repo, [row.source_only ? 2 : 1, row.score, ...points]);
    }
    if (!roster.size || roster.size !== data.total_repos)
      throw Error("Incomplete roster at " + commit);
    editions.set(data.generated_at, { commit, roster });
  }

  let previous = "";
  let prior = new Map<string, number[]>();
  let rubric = "";
  let lastTime = 0;
  return Array.from(editions, ([at, { commit, roster }]) => {
    if (!(Date.parse(at) > lastTime)) throw Error("Review publication order at " + commit);
    lastTime = Date.parse(at);
    if (!previous || affectsScoring(git(
      "diff", "--no-renames", "--name-only", previous, commit, "--",
      ...inputs,
    ).split("\n"))) rubric = commit;

    const rows: Record<string, number[] | null> = {};
    for (const repo of [...new Set([...prior.keys(), ...roster.keys()])].sort()) {
      if (JSON.stringify(prior.get(repo)) !== JSON.stringify(roster.get(repo)))
        rows[repo] = roster.get(repo) ?? null;
    }
    previous = commit;
    prior = roster;
    return { commit, rubric, at, rows };
  });
}

if (process.argv[1]?.endsWith("/scripts/scoreHistory.ts") && process.argv[2] === "--write") {
  const history = projectHistory(process.argv[3] ?? "origin/main");
  const text = JSON.stringify(history, null, 2).replace(
    /\[\s*\d+(?:,\s*\d+){6}\s*\]/g,
    (row) => JSON.stringify(JSON.parse(row)),
  );
  writeFileSync("data/score-history.json", text + "\n");
}
