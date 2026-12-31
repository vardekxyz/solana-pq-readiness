import { reviewedRetests, readerProbe } from "./reviewed";
import { createHash } from "node:crypto";
import { syncFeed } from "./sync";
import { registry, releaseActivity } from "./infrastructure";
import validators from "../data/validator-releases.json";
import protocol from "../data/protocol-map.json";
import { dependencies } from "./graph";
import { blockerHref } from "./blockerLinks";
import projectUpdates from "../data/project-updates.json";
import afterglowMilestones from "../data/afterglow-milestones.json";
import { sdkHistory, fingerprint, unchangedRun } from "./sdkHistory";
import {
  projectRepo,
  originalProjectRepo,
  source,
  reportPath,
  guideLink,
  officialOrigin,
} from "./site";

export type PulseEvent = {
  id: string;
  subject: string;
  downstream: string[];
  category: "readiness" | "validators" | "protocol" | "project" | "interop";
  at: string;
  title: string;
  detail: string;
  href: string;
  action: string;
  evidenceFile?:
    "reviewed-retests" | "allbridge-reader" | "afterglow-milestones";
  /** What `at` records, when the category’s usual label would be wrong. */
  stamp?: string;
  mergeUrl?: string;
  related?: { label: string; href: string };
  retests?: {
    alias?: string;
    version: string;
    href: string;
    controls: string;
    v2: string;
    resultHash: string;
    projects: string[];
  }[];
};

const events = new Map<string, PulseEvent>();

function add(
  key: string,
  event: Omit<PulseEvent, "id" | "downstream">,
  matches?: string[],
) {
  const id =
    officialOrigin +
    "/pulse/#" +
    "update-" +
    createHash("sha256").update(key).digest("hex").slice(0, 20);
  const downstream =
    matches ??
    [
      ...new Set(
        registry.declarations
          .filter(
            (link) =>
              link.upstream === event.subject && link.repo !== event.subject,
          )
          .map((link) => link.repo),
      ),
    ].sort();
  events.set(id, { ...event, id, downstream });
}
const unchanged = syncFeed.changes.filter(
  (c) => c.kind === "retested without change",
);
for (const c of syncFeed.changes) {
  if (c.kind === "retested without change") continue;
  const edge = dependencies.find((e) => e.repo === c.repo);
  add([syncFeed.generatedAt, c.repo, c.kind].join("/"), {
    category: "readiness",
    subject: c.repo,
    at: syncFeed.generatedAt,
    title: c.repo + " · " + c.kind,
    detail:
      c.kind === "repository added"
        ? "First recorded runtime status · " + c.after
        : c.before + " → " + c.after,
    href: reportPath(c.repo),
    action: "View report",
    related: edge
      ? { label: "Trace blocker", href: blockerHref(edge) }
      : { label: "Generate CI", href: guideLink(c.repo, "ci-check") },
  });
}
for (const r of releaseActivity) {
  add(r.evidence, {
    category: "validators",
    subject: r.repo,
    at: r.publishedAt,
    title: r.repo + " · " + r.tag,
    detail: r.prerelease
      ? "Prerelease published. Check the target cluster before testing."
      : "Release published. Check the release notes for the intended cluster.",
    href: r.href,
    action: "Validator history",
    related: { label: "Release notes ↗", href: r.evidence },
  });
}
for (const p of protocol.proposals) {
  const href = "/sync/?simd=" + p.id.slice(5) + "#protocol-map";
  const pr = p.proposal;
  add(pr.url, {
    category: "protocol",
    subject: p.id,
    at: pr.updatedAt,
    title: p.id + " · " + p.title,
    detail:
      (pr.mergedAt
        ? "Proposal merged"
        : pr.draft
          ? "Draft proposal updated"
          : "Proposal PR updated (" + pr.state + ")") +
      ". " +
      p.scope +
      ".",
    href,
    action: "Protocol map",
    related: { label: "Proposal PR ↗", href: pr.url },
  });
  for (const client of p.implementations) {
    const evidence = client.evidence;
    if (!evidence || !("updatedAt" in evidence) || !evidence.updatedAt)
      continue;
    add(p.id + "/" + evidence.url, {
      category: "protocol",
      subject: p.id,
      at: evidence.updatedAt,
      title: p.id + " · " + client.client + " implementation",
      detail: p.title + " · Pull request " + client.status,
      href,
      action: "Check gates",
      related: { label: "Client PR ↗", href: evidence.url },
    });
  }
}
for (const m of afterglowMilestones)
  add(
    "afterglow/" + m.id,
    {
      category: "protocol",
      subject: "blueshift-gg/afterglow",
      at: m.at,
      evidenceFile: "afterglow-milestones",
      stamp: "Deployed",
      title: m.title,
      detail: m.detail,
      href: "/afterglow/",
      action: "Compare clusters",
      related: {
        label: "Deploy transaction ↗",
        href: "https://explorer.solana.com/tx/" + m.signature,
      },
    },
    [],
  );
for (const entry of projectUpdates) {
  const { pr, mergedAt, title, detail, href, action } = entry;
  const { commit } = entry as { commit?: string };
  const current = (entry as { repository?: string }).repository === projectRepo;
  const url = source + "/pull/" + pr;
  // Keep the original Atom IDs and Pulse permalinks across the repository transfer.
  const identity = current ? url : "https://github.com/" + originalProjectRepo + "/pull/" + pr;
  add(identity, {
    category: "project",
    subject: current ? projectRepo : originalProjectRepo,
    at: mergedAt,
    title,
    detail,
    href,
    action,
    ...(current && commit ? { mergeUrl: source + "/commit/" + commit } : {}),
    ...(current ? { related: { label: "PR #" + pr + " ↗", href: url } } : {}),
  });
}
let unchangedSdkRetests = 0;
const batches = new Map<string, typeof reviewedRetests>();
for (const row of reviewedRetests) {
  const key = row.sdk + "/" + row.runId;
  const batch = batches.get(key);
  if (batch) batch.push(row);
  else batches.set(key, [row]);
}
for (const group of batches.values()) {
  const first = group[0]!;
  const versions = group.map((r) => ({
    alias:
      "update-" +
      createHash("sha256")
        .update("retest/" + r.sdk + "/" + r.version)
        .digest("hex")
        .slice(0, 20),
    version: r.version,
    href: r.href,
    controls: r.controls,
    v2: r.v2,
    resultHash: fingerprint(r.outcomes),
    projects: r.projects,
  }));
  const v2Pass = group.filter((r) =>
    r.outcomes
      .filter((outcome) => outcome.format === "v2")
      .every((outcome) => outcome.result === "passed"),
  ).length;
  const downstream = [...new Set(versions.flatMap((r) => r.projects))].sort();
  if (unchangedRun(group, sdkHistory)) {
    unchangedSdkRetests++;
    continue;
  }
  add(
    "retest/" + first.sdk + "/" + first.runId,
    {
      category: "interop",
      subject: first.sdk,
      evidenceFile: "reviewed-retests",
      at: first.testedAt,
      title: first.sdk + " · SDK retest",
      detail:
        versions.length +
        (versions.length === 1 ? " release" : " releases") +
        " last tested in this run · " +
        v2Pass +
        "/" +
        versions.length +
        " passed all V2 fixtures. Check the application separately.",
      href: "/interop/#reviewed-retests",
      action: "Inspect releases",
      related: { label: "Workflow run ↗", href: first.run },
      retests: versions,
    },
    downstream,
  );
}
add(
  "reader/" + readerProbe.repo + "/" + readerProbe.method,
  {
    category: "interop",
    subject: readerProbe.repo,
    evidenceFile: "allbridge-reader",
    at: readerProbe.testedAt,
    title: "Allbridge · Jupiter response reader",
    detail:
      readerProbe.outcomes.filter((r) => r.result === "roundtrip").length +
      " of " +
      readerProbe.outcomes.length +
      " saved transactions returned identical bytes in a local replay. Full application untested.",
    href: readerProbe.href,
    action: "Inspect reader replay",
    related: { label: "Pinned source ↗", href: readerProbe.source },
  },
  [],
);
export const pulse = {
  schemaVersion: 1,
  baseCommit: syncFeed.baseCommit,
  snapshots: {
    readiness: syncFeed.generatedAt,
    interop: [
      readerProbe.testedAt,
      ...reviewedRetests.map((r) => r.testedAt),
    ].sort((a, b) => Date.parse(b) - Date.parse(a))[0],
    validators: validators.generated_at,
    protocol: protocol.generatedAt,
    project: projectUpdates
      .map((entry) => entry.mergedAt)
      .sort()
      .at(-1)!,
  },
  baseAt: syncFeed.baseAt,
  unchanged: unchanged.length,
  unchangedSdkRetests,
  events: [...events.values()].sort(
    (a, b) => Date.parse(b.at) - Date.parse(a.at),
  ),
};
export const retestGroups = [...new Set(dependencies.map((e) => e.family))]
  .map((family) => ({
    family,
    count: dependencies.filter((e) => e.family === family).length,
    href:
      "/sync/?view=3d&family=" +
      encodeURIComponent(family) +
      "#dependency-graph",
  }))
  .sort((a, b) => b.count - a.count);

export const watchSubjects = [
  ...new Set([
    ...registry.nodes.map((n) => n.repo),
    ...pulse.events.map((e) => e.subject),
  ]),
].sort();
