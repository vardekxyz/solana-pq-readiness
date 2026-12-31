import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";
import { offlineSamples } from "../src/offline.ts";
import { summarizeSlot } from "../src/slot.ts";

const root = new URL("..", import.meta.url);
const exporter = new URL("../src/export.ts", import.meta.url);
const timestamp = "2026-12-27T07:30:00.000Z";
const end = Date.parse(timestamp) / 1000;

function run(args: string[]) {
  return spawnSync(
    process.execPath,
    ["--import", "tsx", exporter.pathname, ...args],
    {
      cwd: root.pathname,
      encoding: "utf8",
    },
  );
}

function journal(directory: string) {
  const path = join(directory, "journal.sqlite");
  const db = new DatabaseSync(path);
  db.exec(
    "CREATE TABLE slots(slot INTEGER PRIMARY KEY, time INTEGER NOT NULL, result TEXT NOT NULL)",
  );
  const row = summarizeSlot({
    ...offlineSamples()[0],
    slot: 1,
    blockTime: end,
  });
  const insert = db.prepare("INSERT INTO slots VALUES (?, ?, ?)");
  for (const [slot, time] of [
    [0, end - 7 * 86400],
    [1, end - 1],
    [2, end],
    [3, end + 1],
  ] as const)
    insert.run(slot, time, JSON.stringify({ ...row, slot, time }));
  db.close();
  return path;
}

test("fixed-end export includes the boundary and excludes later observations", () => {
  const directory = mkdtempSync(join(tmpdir(), "solpq-export-"));
  try {
    const db = journal(directory);
    const out = join(directory, "snapshot.json");
    const result = run([out, "--journal", db, "--end", timestamp]);
    assert.equal(result.status, 0, result.stderr);
    const data = JSON.parse(readFileSync(out, "utf8"));
    assert.equal(data.windowEnd, timestamp);
    assert.equal(data.windows.day.blocks, 2);
    assert.equal(data.windows.day.lastSlot, 2);
    assert.equal(data.windows.week.blocks, 2);
    const latest = run([out, "--journal", db]);
    assert.equal(latest.status, 0, latest.stderr);
    assert.equal(JSON.parse(readFileSync(out, "utf8")).windows.day.lastSlot, 3);
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});

test("fixed-end export rejects invalid, future and journal-overwriting requests", () => {
  const directory = mkdtempSync(join(tmpdir(), "solpq-export-"));
  try {
    const db = journal(directory);
    for (const args of [
      [
        join(directory, "out.json"),
        "--journal",
        db,
        "--end",
        "2026-12-27T07:30:00Z",
      ],
      [
        join(directory, "out.json"),
        "--journal",
        db,
        "--end",
        "2026-12-27T07:30:02.000Z",
      ],
      [db, "--journal", db, "--end", timestamp],
      [db + "-wal", "--journal", db],
      [join(directory, "out.json"), "--journal", db, "--journal", db],
    ])
      assert.equal(run(args).status, 1, args.join(" "));
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});
