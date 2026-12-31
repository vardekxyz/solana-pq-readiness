import {
  mkdirSync,
  readdirSync,
  readFileSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { dirname, join } from "node:path";
import { publicReport, reportBadge } from "../lib/publicReport";
import { scanStatus } from "../lib/scanStatus";
import snapshot from "../data/scoreboard.json";

// Regenerate the same public badge and JSON paths as the hosted reports.
const assets = new Map<string, string>();
function add(url: string, content: string) {
  const file = join("public", new URL(url).pathname);
  if (assets.has(file)) throw new Error("Duplicate report file " + file);
  assets.set(file, content);
}

for (const row of snapshot.repos) {
  if (!/^[\w-]+\/[\w.-]+$/.test(row.repo) || /^\.+$/.test(row.repo.split("/")[1]))
    throw new Error("Invalid repository slug");
  const report = publicReport(
    row,
    snapshot.generated_at,
    scanStatus(row, snapshot),
  );
  add(report.links.badge, reportBadge(report));
  add(report.links.json, JSON.stringify(report) + "\n");
}

// Repeated builds must retire removed slugs. Only clean generated file
// patterns, leaving other public assets and directories alone.
for (const [root, extension] of [
  ["public/badge", ".svg"],
  ["public/repositories", ".json"],
]) {
  mkdirSync(root, { recursive: true });
  for (const owner of readdirSync(root, { withFileTypes: true })) {
    if (!owner.isDirectory()) continue;
    const dir = join(root, owner.name);
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
      if (!entry.isFile() || !entry.name.endsWith(extension)) continue;
      const file = join(dir, entry.name);
      const previous = readFileSync(file, "utf8");
      if (previous === assets.get(file)) {
        assets.delete(file);
        continue;
      }
      const generated = extension === ".svg"
        ? previous.includes(" · SolPQ track ")
        : JSON.parse(previous).links?.json?.endsWith(
            "/repositories/" + owner.name + "/" + entry.name,
          );
      if (!generated) throw new Error("Unexpected public asset " + file);
      unlinkSync(file);
    }
  }
}

for (const [file, content] of assets) {
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, content, { flag: "wx" });
}
