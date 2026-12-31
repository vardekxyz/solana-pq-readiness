// Read-only client for Blueshift's public Afterglow API, one host per cluster.
// Every body is checked before it is shown. Field meanings follow the API guide at
// https://github.com/blueshift-gg/afterglow/blob/5e7429b5c07bd1eb60ed18880a6a5822f5889659/README.md#api-guide
// scripts/afterglow-capture.mjs runs this file directly in Node: keep it free of imports.

export const clusters = ["mainnet", "testnet", "devnet", "edgenet"] as const;
export type Cluster = (typeof clusters)[number];
export const clusterNames: Record<Cluster, string> = {
  mainnet: "Mainnet",
  testnet: "Testnet",
  devnet: "Devnet",
  edgenet: "Edgenet",
};
export const api = (cluster: Cluster) =>
  `https://${cluster}.afterglow.blueshift.gg/api`;

export const THRESHOLD = 60;
export const PAGE = 100;
const MAX_PAGES = 5;
const FRESH_MS = 60_000; // The API refreshes its key snapshot every 60 s.
export const STALE_MS = 5 * 60_000; // The API calls its own index unhealthy after this.
export const SAVED_STALE_MS = 24 * 60 * 60_000;

/** Stake is a decimal string of lamports. Cluster totals exceed 2^53. */
export type Summary = {
  registeredStake: string;
  lockedStake: string;
  totalStake: string;
  registeredValidators: number;
  lockedValidators: number;
  totalValidators: number;
  epoch: number | null;
  latestFinalizedSlot: number | null;
  latestPqFinalSlot: number | null;
};
export type CheckpointState =
  "collecting" | "offchain" | "program" | "program-unknown" | "pq";
export type Checkpoint = {
  slot: number;
  hash: string;
  state: CheckpointState;
  signers: number;
  signedStake: string;
  /** Null when the API cannot tell whether every signer's key was locked. */
  lockedStake: string | null;
  totalStake: string;
};
export type Health = "ok" | "behind" | "unknown";
export type First = { slot: number; proven: boolean; checked: number };
export type SummaryReading = {
  observedAt: string;
  health: Health;
  summary: Summary;
};
export type CheckpointReading = {
  observedAt: string;
  /** The newest few to display, finalized and collecting together. */
  checkpoints: Checkpoint[];
  /** Kept apart because newer pending checkpoints can fill the display rows. */
  latestFinalizedSlot: number | null;
  /** Null when no PQ-final checkpoint was found in the pages checked. */
  first: First | null;
};

const bad = (what: string): never => {
  throw new Error("Unexpected Afterglow " + what);
};

/** Keep lamport amounts exact: JSON numbers above 2^53 lose digits. */
export function parseExact(text: string): unknown {
  if (text.length > 2_000_000) bad("response size");
  return JSON.parse(
    text.replace(/"((?:[a-z]+_)?stake)"\s*:\s*(\d+)(?=\s*[,}])/g, '"$1":"$2"'),
  );
}
type Row = Record<string, unknown>;
const row = (value: unknown): Row =>
  value && typeof value === "object" && !Array.isArray(value)
    ? (value as Row)
    : bad("shape");
const count = (value: unknown, name: string): number =>
  Number.isSafeInteger(value) && (value as number) >= 0
    ? (value as number)
    : bad(name);
const countOrNull = (value: unknown, name: string) =>
  value === null ? null : count(value, name);
const stake = (value: unknown, name: string): string =>
  typeof value === "string" && /^\d{1,20}$/.test(value) ? value : bad(name);
const list = (value: unknown): Row[] =>
  Array.isArray(value) ? value.map(row) : bad("list");
const within = (part: string, whole: string, name: string) => {
  if (BigInt(part) > BigInt(whole)) bad(name);
};

/**
 * Percent of `total`, cut (never rounded up) at six decimals. Null without a total.
 * Any stake above zero returns at least 0.000001 so that it never reads as zero.
 */
export function share(part: string | null, total: string): number | null {
  if (part === null || BigInt(total) === 0n) return null;
  const millionths = (BigInt(part) * 100_000_000n) / BigInt(total);
  return Number(millionths || (BigInt(part) ? 1n : 0n)) / 1_000_000;
}
/** The rule the program and the API both use: part * 10000 >= total * 6000. */
export function meetsThreshold(part: string, total: string) {
  return BigInt(total) > 0n && BigInt(part) * 10_000n >= BigInt(total) * 6_000n;
}
/** Two decimals, cut rather than rounded so 59.999% never reads as 60%. */
export function formatShare(value: number | null) {
  if (value === null) return "Unknown";
  if (value === 0) return "0%";
  if (value < 0.01) return "<0.01%";
  return Math.floor(value * 100 + 1e-6) / 100 + "%";
}
/** The API rounds to four decimals. The extra 0.000002 covers `share`'s own cut. */
const PERCENT_ERROR = 0.00005 + 0.000002;
function samePercent(reported: unknown, part: string, total: string) {
  const expected = share(part, total);
  if (
    expected === null
      ? reported !== null
      : typeof reported !== "number" ||
        Math.abs(reported - expected) > PERCENT_ERROR
  )
    bad("percentage");
}

/** Ten checkpoints at the default interval of 64 slots. */
const MAX_READ_GAP = 640;

export function parseSummary(text: string): Summary {
  const data = row(parseExact(text));
  const result: Summary = {
    registeredStake: stake(data.registered_stake, "registered stake"),
    lockedStake: stake(data.locked_stake, "locked stake"),
    totalStake: stake(data.total_stake, "total stake"),
    registeredValidators: count(data.registered_validators, "validator count"),
    lockedValidators: count(data.locked_validators, "validator count"),
    totalValidators: count(data.total_validators, "validator count"),
    epoch: countOrNull(data.epoch, "epoch"),
    latestFinalizedSlot: countOrNull(data.latest_finalized_slot, "slot"),
    latestPqFinalSlot: countOrNull(data.latest_pq_final_slot, "slot"),
  };
  within(result.registeredStake, result.totalStake, "registered stake");
  within(result.lockedStake, result.registeredStake, "locked stake");
  if (result.lockedValidators > result.registeredValidators)
    bad("validator count");
  samePercent(
    data.registered_stake_pct,
    result.registeredStake,
    result.totalStake,
  );
  samePercent(data.locked_stake_pct, result.lockedStake, result.totalStake);
  // The API reads these two slots one after the other, so a checkpoint indexed in
  // between can be PQ-final before it appears as finalized. It is both.
  const pq = result.latestPqFinalSlot;
  if (pq !== null) {
    const finalized = result.latestFinalizedSlot ?? pq;
    if (pq - finalized > MAX_READ_GAP) bad("slot order");
    result.latestFinalizedSlot = Math.max(finalized, pq);
  }
  return result;
}

function base(data: Row, hash: unknown) {
  const result = {
    slot: count(data.slot, "slot"),
    hash:
      typeof hash === "string" && /^[0-9a-f]{64}$/.test(hash)
        ? hash
        : bad("hash"),
    signers: count(data.signers, "signer count"),
    signedStake: stake(data.signed_stake, "signed stake"),
    totalStake: stake(data.total_stake, "total stake"),
  };
  within(result.signedStake, result.totalStake, "signed stake");
  return result;
}

/** Checkpoints that the program finalized onchain at 60% of signed stake. */
export function parseFinalized(text: string): Checkpoint[] {
  const rows = list(parseExact(text)).map((data): Checkpoint => {
    const common = base(data, data.bank_hash);
    if (
      data.state !== "finalized" ||
      !meetsThreshold(common.signedStake, common.totalStake)
    )
      bad("finalized checkpoint");
    const lockedStake =
      data.locked_stake === null
        ? null
        : stake(data.locked_stake, "locked stake");
    const final = data.pq_final;
    if (final !== null && typeof final !== "boolean") bad("PQ-final flag");
    if (lockedStake !== null) {
      within(lockedStake, common.signedStake, "locked stake");
      if (final !== meetsThreshold(lockedStake, common.totalStake))
        bad("PQ-final flag");
    }
    return {
      ...common,
      lockedStake,
      state: final === null ? "program-unknown" : final ? "pq" : "program",
    };
  });
  if (rows.some((r, i) => i > 0 && r.slot >= rows[i - 1]!.slot))
    bad("checkpoint order");
  return rows;
}

/** Checkpoints still collecting signatures at the coordinator. */
export function parsePending(text: string): Checkpoint[] {
  return list(parseExact(text)).map((data): Checkpoint => {
    const common = base(data, data.bank_hash);
    const lockedStake = stake(data.locked_stake, "locked stake");
    within(lockedStake, common.signedStake, "locked stake");
    samePercent(data.signed_stake_pct, common.signedStake, common.totalStake);
    samePercent(data.locked_stake_pct, lockedStake, common.totalStake);
    if (data.threshold_pct !== THRESHOLD) bad("threshold");
    const quorum = meetsThreshold(common.signedStake, common.totalStake);
    if (data.state !== (quorum ? "final_offchain" : "pending"))
      bad("pending checkpoint");
    return {
      ...common,
      lockedStake,
      state: quorum ? "offchain" : "collecting",
    };
  });
}

/**
 * The earliest PQ-final slot in an index read newest first. It is proven only when
 * the read reached the start of a healthy index and every earlier checkpoint is
 * known not to be PQ-final. Otherwise it is only the earliest one we observed.
 */
export function earliestPqFinal(
  rows: Checkpoint[],
  reachedStart: boolean,
  health: Health,
): First | null {
  const first = rows.findLast((r) => r.state === "pq");
  if (!first) return null;
  return {
    slot: first.slot,
    checked: rows.length,
    proven:
      reachedStart &&
      health === "ok" &&
      rows.every((r) => r.slot >= first.slot || r.state === "program"),
  };
}

type Resource = { at: number; status: number; body: string };
const inFlight = new Map<string, Promise<Resource>>();
const storageKey = (url: string) => "solpq-afterglow:" + url;

function remembered(url: string): Resource | null {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey(url)) ?? "");
    const age = Date.now() - saved.at;
    return typeof saved.body === "string" &&
      typeof saved.status === "number" &&
      age >= 0 &&
      age < FRESH_MS
      ? saved
      : null;
  } catch {
    return null;
  }
}

function remember(url: string, result: Resource) {
  try {
    sessionStorage.setItem(storageKey(url), JSON.stringify(result));
  } catch {
    // Storage can be full or disabled. The reading still works.
  }
}

/** One request per URL at a time, reused for a minute across SolPQ pages. */
function resource(url: string, force: boolean): Promise<Resource> {
  const running = inFlight.get(url);
  if (running) return running;
  const recent = force ? null : remembered(url);
  if (recent) return Promise.resolve(recent);
  const request = (async () => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(url, {
        cache: "no-store",
        credentials: "omit",
        referrerPolicy: "no-referrer",
        signal: controller.signal,
      });
      const result = {
        at: Date.now(),
        status: response.status,
        body: await response.text(),
      };
      return result;
    } finally {
      clearTimeout(timer);
      inFlight.delete(url);
    }
  })();
  inFlight.set(url, request);
  return request;
}
async function read<T>(
  url: string,
  parse: (text: string) => T,
  force: boolean,
) {
  const result = await resource(url, force);
  if (result.status !== 200)
    throw new Error("Afterglow answered " + result.status);
  const value = parse(result.body);
  remember(url, result); // Only a body that passed its checks is reused.
  return { at: result.at, value };
}
const iso = (...times: number[]) => new Date(Math.min(...times)).toISOString();

async function readHealth(url: string, force: boolean): Promise<Health> {
  try {
    const result = await resource(url, force);
    if (result.status === 200) remember(url, result);
    return result.status === 200
      ? "ok"
      : result.status === 503
        ? "behind"
        : "unknown";
  } catch {
    return "unknown";
  }
}

export async function loadSummary(
  cluster: Cluster,
  force = false,
): Promise<SummaryReading> {
  const [summary, health] = await Promise.all([
    read(api(cluster) + "/v1/summary", parseSummary, force),
    readHealth(api(cluster) + "/health", force),
  ]);
  return { observedAt: iso(summary.at), health, summary: summary.value };
}

export async function loadCheckpoints(
  cluster: Cluster,
  { summary, health }: SummaryReading,
  force = false,
): Promise<CheckpointReading> {
  const url = api(cluster) + "/v1/checkpoints?limit=" + PAGE;
  const [page, pending] = await Promise.all([
    read(url, parseFinalized, force),
    read(api(cluster) + "/v1/pending", parsePending, force),
  ]);
  const rows = [...page.value];
  let reachedStart = rows.length < PAGE;
  // Look for the first PQ-final checkpoint only once the API reports one.
  if (summary.latestPqFinalSlot !== null || rows.some((r) => r.state === "pq"))
    try {
      for (let n = 1; n < MAX_PAGES && !reachedStart; n++) {
        const before = rows.at(-1)!.slot;
        const older = (
          await read(url + "&before=" + before, parseFinalized, force)
        ).value;
        if (older.some((r) => r.slot >= before)) bad("checkpoint order");
        rows.push(...older);
        reachedStart = older.length < PAGE;
      }
    } catch {
      // Keep the latest checkpoints. The first PQ-final one stays unproven.
    }
  return {
    observedAt: iso(page.at, pending.at),
    checkpoints: merge(page.value, pending.value),
    latestFinalizedSlot: page.value[0]?.slot ?? null,
    first: earliestPqFinal(rows, reachedStart, health),
  };
}

export function merge(finalized: Checkpoint[], pending: Checkpoint[]) {
  const done = new Set(finalized.map((r) => r.slot));
  return [...finalized, ...pending.filter((r) => !done.has(r.slot))]
    .sort((a, b) => b.slot - a.slot)
    .slice(0, 8);
}

export type Phase = "saved" | "checking" | "live" | "failed";
export type Freshness = {
  tone: "live" | "warn" | "idle" | "error";
  label: string;
  note: string;
};
/** One wording for every place that shows a reading. `now` is null before hydration. */
export function freshness(
  reading: SummaryReading | null,
  fromApi: boolean,
  phase: Phase,
  now: number | null,
): Freshness {
  if (!reading)
    return phase === "checking"
      ? { tone: "idle", label: "Checking", note: "Reading the public API." }
      : {
          tone: "error",
          label: "Unavailable",
          note: "No valid reading. These values are unknown, not zero.",
        };
  const age = now === null ? 0 : now - Date.parse(reading.observedAt);
  if (!fromApi) {
    const old = age > SAVED_STALE_MS;
    if (phase === "failed")
      return {
        tone: "warn",
        label: old ? "Stale snapshot" : "Saved snapshot",
        note: "The live check failed, so this is our last reviewed reading.",
      };
    return {
      tone: old ? "warn" : "idle",
      label: old ? "Stale snapshot" : "Saved snapshot",
      note:
        phase === "checking"
          ? "Checking for a newer reading."
          : "Our last reviewed reading.",
    };
  }
  if (phase === "failed")
    return {
      tone: "warn",
      label: "Last reading",
      note: "The latest check failed.",
    };
  if (reading.health === "behind")
    return {
      tone: "warn",
      label: "Source behind",
      note: "Afterglow reports that its index or signature stream is behind.",
    };
  if (age > STALE_MS)
    return {
      tone: "warn",
      label: "Stale",
      note: "Read more than five minutes ago. Refresh to check again.",
    };
  if (reading.health === "unknown")
    return {
      tone: "warn",
      label: "Health unknown",
      note: "The values loaded, but the API’s health check did not.",
    };
  return { tone: "live", label: "Live", note: "Read from the public API." };
}

const stampFormat = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "UTC",
});
export const stamp = (time: string) =>
  stampFormat.format(new Date(time)) + " UTC";
export const slotNumber = (slot: number) => slot.toLocaleString("en-US");
