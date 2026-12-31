import {
  closeSync,
  openSync,
  renameSync,
  writeFileSync,
  realpathSync,
  unlinkSync,
} from "node:fs";
import { resolve, dirname, basename } from "node:path";
import { DatabaseSync } from "node:sqlite";
import type { SlotResult } from "./slot.ts";
import { snapshot } from "./windows.ts";

const CANONICAL_UTC = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.000Z$/;
const WEEK_SECONDS = 7 * 86400;

type Options = { journal: string; out: string; end?: number };

function parseEnd(value: string) {
  if (!CANONICAL_UTC.test(value))
    throw Error(
      "--end must be canonical whole-second UTC, for example 2026-12-27T07:30:00.000Z",
    );
  const parsed = Date.parse(value);
  if (!Number.isSafeInteger(parsed) || new Date(parsed).toISOString() !== value)
    throw Error("--end must be a valid canonical UTC time");
  return parsed / 1000;
}

function options(argv: string[]): Options {
  let out: string | undefined;
  let journal = "out/mainnet.sqlite";
  let hasJournal = false;
  let end: number | undefined;
  for (let index = 0; index < argv.length; index++) {
    const value = argv[index];
    if (value === "--end") {
      if (end !== undefined || !argv[index + 1])
        throw Error("--end needs one value");
      end = parseEnd(argv[++index]);
    } else if (value === "--journal") {
      if (hasJournal || !argv[index + 1])
        throw Error("--journal needs one value");
      journal = argv[++index];
      hasJournal = true;
    } else if (value.startsWith("-")) {
      throw Error("Usage: snapshot [output] [--end UTC] [--journal SQLITE]");
    } else if (out === undefined) {
      out = value;
    } else {
      throw Error("Usage: snapshot [output] [--end UTC] [--journal SQLITE]");
    }
  }
  const result = { journal, out: out ?? "out/laserstream.json", end };
  const output = resolve(
    realpathSync(dirname(result.out)),
    basename(result.out),
  );
  const database = realpathSync(result.journal);
  if (
    [
      database,
      database + "-wal",
      database + "-shm",
      database + "-journal",
    ].includes(output) ||
    resolve(result.journal) === resolve(result.out)
  )
    throw Error("output must not replace the read-only journal");
  return result;
}

function exportSnapshot(argv = process.argv.slice(2)) {
  const args = options(argv);
  const db = new DatabaseSync(args.journal, { readOnly: true });
  try {
    db.exec("BEGIN");
    const latest = Number(
      db.prepare("SELECT max(time) AS t FROM slots").get()?.t,
    );
    if (!Number.isSafeInteger(latest)) throw Error("No finalized observations");
    const end = args.end ?? latest;
    if (end > latest)
      throw Error("--end is after the latest finalized observation");
    function* rows(): Generator<SlotResult> {
      for (const row of db
        .prepare(
          "SELECT result FROM slots WHERE time > ? AND time <= ? ORDER BY slot",
        )
        .iterate(end - WEEK_SECONDS, end))
        yield JSON.parse(String(row.result));
    }
    const result = snapshot(rows(), end);
    const temporary = args.out + "." + process.pid + ".tmp";
    if (resolve(args.journal) === resolve(temporary))
      throw Error("temporary output must not replace the read-only journal");
    const descriptor = openSync(temporary, "wx", 0o600);
    try {
      try {
        writeFileSync(descriptor, JSON.stringify(result) + "\n");
      } finally {
        closeSync(descriptor);
      }
      renameSync(temporary, args.out);
    } catch (error) {
      unlinkSync(temporary);
      throw error;
    }
    const {
      blocks,
      nonVotes,
      measured,
      over8192,
      over12288,
      missingCu,
      unsampledSlotNumbers,
    } = result.windows.day;
    console.log({
      blocks,
      nonVotes,
      measured,
      over8192,
      over12288,
      missingCu,
      unsampledSlotNumbers,
    });
    return result;
  } finally {
    db.close();
  }
}

try {
  exportSnapshot();
} catch (error) {
  console.error(
    error instanceof Error ? error.message : "Unable to export snapshot",
  );
  process.exitCode = 1;
}
