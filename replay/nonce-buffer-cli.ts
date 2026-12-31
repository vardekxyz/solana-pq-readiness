import { writeFileSync } from "node:fs";
import { nonceBufferReport } from "./nonce-buffer";

async function main() {
  const out = process.argv[2] ?? "public/nonce-buffer.json";
  writeFileSync(out, JSON.stringify(await nonceBufferReport(), null, 2) + "\n");
}

main().catch((error: unknown) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
