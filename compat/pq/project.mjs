// Run inside a temporary directory with the project's locked dependencies.
import { readFileSync } from "node:fs";
import { runSuite } from "./run.mjs";
import { verifyWire } from "./verify.mjs";

const { vectors } = JSON.parse(readFileSync("pq-vectors.json", "utf8"));
const report = await runSuite(
  ({ wire_hex }) => verifyWire(Uint8Array.from(Buffer.from(wire_hex, "hex"))),
  vectors,
);
console.log(JSON.stringify(report));
process.exitCode = report.passed === report.tested ? 0 : 1;
