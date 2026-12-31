import { replayProgram } from "./program-signers.ts";
import { checkModel, hashes } from "./week-provenance.ts";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { study } from "./week-summary.ts";
import { slotHeader, slotCsv } from "./slot-csv.ts";
const date = process.argv[2];
if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) throw Error("Expected UTC date");
const dir = "out/week-" + date;
const model = checkModel(dir);
const read = (file: string) =>
  JSON.parse(readFileSync(dir + "/" + file + ".json", "utf8"));
const { rows, result } = study(date, read("plan"), (slot) =>
  read(String(slot)),
);
if (
  process.argv.length > 5 ||
  (process.argv[4] && process.argv[4] !== "--squads")
)
  throw Error("Unexpected export option");
const programReplay = process.argv[4]
  ? await replayProgram(rows, "Squads v4")
  : undefined;
const dest = process.argv[3] ?? "out";
mkdirSync(dest, { recursive: true });
const lines = [slotHeader, ...rows.map(slotCsv)];
const csv = lines.join("\n") + "\n";
const provenance = {
  generatedAt: new Date().toISOString(),
  modelVersion: 1,
  csvSha256: createHash("sha256").update(csv).digest("hex"),
  modelSha256: {
    ...model,
    ...hashes([
      "week-summary",
      "slot-csv",
      ...(programReplay ? ["program-signers"] : []),
    ]),
  },
  validation:
    "fixtures/check_week.py compares three predetermined slots per day against the Python reference at 17 limits and four adoption levels. --capacity also checks up to 50 budget-constrained slots. This is a spot check only.",
};
writeFileSync(dest + "/mainnet-week-slots.csv", csv);
writeFileSync(
  dest + "/mainnet-week.json",
  JSON.stringify({ ...result, programReplay, provenance }, null, 2) + "\n",
);
console.log(result.blocks, result.groups.all);
