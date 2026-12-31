import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, existsSync } from "node:fs";

export function hashes(names: string[]) {
  return Object.fromEntries(
    names.map((name) => [
      name + ".ts",
      createHash("sha256")
        .update(readFileSync(new URL("./" + name + ".ts", import.meta.url)))
        .digest("hex"),
    ]),
  );
}
export function checkModel(dir: string, initialize = false) {
  const model = hashes([
    "base58",
    "model",
    "wire",
    "scenarios",
    "packing",
    "slot",
    "week-model",
    "rpc",
  ]);
  const path = dir + "/model.json";
  if (initialize && !existsSync(dir + "/plan.json") && !existsSync(path))
    writeFileSync(path, JSON.stringify(model), { flag: "wx" });
  if (!existsSync(path) || readFileSync(path, "utf8") !== JSON.stringify(model))
    throw Error(
      "Model differs from cache. Archive the study directory and collect again.",
    );
  return model;
}
