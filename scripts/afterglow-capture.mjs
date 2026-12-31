// Save one reviewed reading of the public Afterglow API as the site's fallback.
// Run by hand with Node 22.18 or newer: node scripts/afterglow-capture.mjs
// Read the diff before committing. Bodies stay verbatim so tests can replay them.
import { writeFileSync } from "node:fs";
import {
  api,
  clusters,
  parseFinalized,
  parsePending,
  parseSummary,
} from "../lib/afterglow.ts";

const paths = {
  summary: ["/v1/summary", parseSummary],
  checkpoints: ["/v1/checkpoints?limit=100", parseFinalized],
  pending: ["/v1/pending", parsePending],
  health: ["/health", (text) => text],
};
const bodies = {};
const observedAt = new Date().toISOString();
for (const cluster of clusters)
  bodies[cluster] = Object.fromEntries(
    await Promise.all(
      Object.entries(paths).map(async ([name, [path, parse]]) => {
        const response = await fetch(api(cluster) + path, {
          signal: AbortSignal.timeout(15000),
        });
        if (!response.ok)
          throw new Error(`${cluster}${path} answered ${response.status}`);
        const body = await response.text();
        parse(body);
        return [name, body.trim()];
      }),
    ),
  );
writeFileSync(
  new URL("../data/afterglow.json", import.meta.url),
  JSON.stringify({ schemaVersion: 1, observedAt, clusters: bodies }, null, 2) +
    "\n",
);
console.log("Saved four validated readings at " + observedAt);
