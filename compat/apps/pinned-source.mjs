import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";
import { setTimeout as wait } from "node:timers/promises";

const attempts = 5;

function retryDelay(header, attempt, rng) {
  const backoff = 1000 * 2 ** (attempt - 1);
  // Spread concurrent CI retries so a shared 503 burst is less likely to realign.
  const jittered = backoff + Math.floor(rng() * (backoff / 4));
  if (!header) return jittered;
  const ms = /^\d+$/.test(header)
    ? Number(header) * 1000
    : Date.parse(header) - Date.now();
  return Number.isNaN(ms) ? jittered : Math.max(jittered, ms);
}

async function download(url, fetchImpl, sleep, rng) {
  for (let attempt = 1; ; attempt++) {
    let failure, retryAfter;
    try {
      const response = await fetchImpl(url, {
        signal: AbortSignal.timeout(30000),
      });
      if (response.ok) return Buffer.from(await response.arrayBuffer());
      const status = response.status;
      await response.body?.cancel().catch(() => {});
      failure = new Error(`HTTP ${status}`);
      if (status !== 408 && status !== 429 && status < 500) throw failure;
      retryAfter = response.headers.get("retry-after");
    } catch (error) {
      // This request's only abort signal is its per-attempt timeout.
      if (
        !(error instanceof TypeError) &&
        !["TimeoutError", "AbortError"].includes(error.name)
      )
        throw error;
      failure = error;
    }
    const delay = retryDelay(retryAfter, attempt, rng);
    // Never retry earlier than requested, or wait indefinitely in CI.
    if (attempt === attempts || delay > 30000) {
      throw new Error(
        `Pinned source unavailable after ${attempt} ${attempt === 1 ? "attempt" : "attempts"}: ${failure.message}`,
        { cause: failure },
      );
    }
    console.error(
      `Pinned source: ${failure.message}. Retrying in ${delay} ms (${attempt + 1}/${attempts}).`,
    );
    await sleep(delay);
  }
}

export async function readPinnedSource({
  url,
  sha256,
  sourceFile,
  fetchImpl = fetch,
  sleep = wait,
  rng = Math.random,
}) {
  const bytes =
    sourceFile === undefined
      ? await download(url, fetchImpl, sleep, rng)
      : await readFile(sourceFile);
  // Only transport errors are retryable. Never substitute a different file.
  assert.equal(
    createHash("sha256").update(bytes).digest("hex"),
    sha256,
    "Unexpected source file",
  );
  return bytes;
}
