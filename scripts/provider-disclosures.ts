import { readFileSync, writeFileSync } from "node:fs";
import { isDeepStrictEqual } from "node:util";
import { providers } from "../lib/providers";

const drafts = [];
for (const provider of providers)
  for (const service of provider.services) {
    if (
      service.term?.startedOn &&
      Date.parse(service.term.startedOn) > Date.now()
    )
      throw Error(
        "Publish support only after its confirmed start for " + service.dataset,
      );
    const file = "public" + service.dataset;
    const text = readFileSync(file, "utf8");
    const data = JSON.parse(text);
    if (
      data.source !== service.source ||
      data.cluster !== "mainnet-beta" ||
      data.commitment !== "finalized" ||
      data.schemaVersion !== 1
    )
      throw Error("Source mismatch for " + file);
    const { attribution, support } = service.metadata;
    if (
      data.attribution === attribution &&
      isDeepStrictEqual(data.support, support)
    )
      continue;
    drafts.push({
      file,
      body:
        JSON.stringify(
          { ...data, attribution, support },
          null,
          text.includes("\n  ") ? 2 : undefined,
        ) + "\n",
    });
  }
if (drafts.length && process.argv[2] !== "--write")
  throw Error(
    "Stale disclosures. Run pnpm disclosures --write and review " +
      drafts.map((d) => d.file).join(", "),
  );
for (const draft of drafts) writeFileSync(draft.file, draft.body);
