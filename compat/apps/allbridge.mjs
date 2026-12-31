// Replay the pinned project's private response reader. No live Jupiter calls.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { runInNewContext } from "node:vm";
import { parseArgs } from "node:util";
import { readPinnedSource } from "./pinned-source.mjs";
import ts from "typescript";
import { VersionedTransaction } from "@solana/web3.js";

const repo = "allbridge-io/allbridge-core-js-sdk";
const commit = "430762bfa18d748a9b61e2b0cf0bf04301b10c02";
const path = "src/services/bridge/sol/jupiter-service.ts";
const sha256 =
  "353b5a2bb7a10d86256a24d9e3c4abc37ee699c5f3d0f92feb1d47302379a75a";
const { values } = parseArgs({
  options: {
    source: { type: "string" },
    json: { type: "boolean" },
    record: { type: "boolean" },
    compare: { type: "boolean" },
  },
});
const code = await readPinnedSource({
  url: `https://raw.githubusercontent.com/${repo}/${commit}/${path}`,
  sha256,
  sourceFile: values.source,
});
const sdk = "@solana/web3.js";
const version = createRequire(import.meta.url)(sdk + "/package.json").version;
assert.equal(version, "1.98.4");
const wires = JSON.parse(
  readFileSync(new URL("../wires.json", import.meta.url)),
);

// Only the experimental arm changes the method. Dispatch on the bytes,
// never the fixture label. The pinned project itself stays untouched.
function adapt(source) {
  const call = "VersionedTransaction.deserialize(swapTransactionBuf)";
  assert.equal(source.split(call).length, 2);
  return source
    .replace(
      "import { VersionedTransaction }",
      "import { TransactionV2, VersionedTransaction }",
    )
    .replace(
      call,
      `swapTransactionBuf[0] === 0x82
      ? await TransactionV2.from(swapTransactionBuf)
      : ${call}`,
    );
}

async function replay(source, decoder, v2) {
  const js = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2022,
    },
  }).outputText;
  const outcomes = [];
  for (const { transaction, format, wire, bytes } of wires) {
    const input = Buffer.from(wire, "base64");
    assert.equal(input.length, bytes);
    let attempted = false,
      refusal;
    const modules = new Map([
      [
        sdk,
        {
          TransactionV2: {
            async from(buf) {
              assert.deepEqual(buf, input);
              assert.ok(v2);
              attempted = true;
              return await v2.from(buf);
            },
          },
          VersionedTransaction: {
            deserialize(buf) {
              assert.deepEqual(buf, input);
              attempted = true;
              try {
                return decoder.deserialize(buf);
              } catch (error) {
                refusal = error;
                throw error;
              }
            },
          },
        },
      ],
      [
        "@solana/spl-token",
        { NATIVE_MINT: "So11111111111111111111111111111111111111112" },
      ],
      [
        "axios",
        {
          default: {
            get: async () => ({ data: { inAmount: "1" } }),
            post: async () => ({ data: { swapTransaction: wire } }),
          },
        },
      ],
      ...[
        "big.js",
        "../../../chains",
        "../../../exceptions",
        "../../../models",
        "../../../utils/calculation",
        "../../utils/sol/compute-budget",
      ].map((key) => [key, {}]),
    ]);
    const exports = {};
    runInNewContext(
      js,
      {
        exports,
        Buffer,
        require(name) {
          assert.ok(modules.has(name), name);
          return modules.get(name);
        },
      },
      { timeout: 2000 },
    );
    const reader = new exports.JupiterService(
      {},
      { jupiterUrl: "https://fixture.invalid" },
    );
    let result;
    try {
      const { tx } = await reader.getJupiterSwapTx(
        "fixture",
        "fixture",
        "1",
        true,
      );
      assert.ok(attempted && !refusal);
      assert.equal(
        tx.version,
        format === "legacy" ? "legacy" : Number(format.slice(1)),
      );
      assert.deepEqual(Buffer.from(tx.serialize()), input);
      result = "roundtrip";
    } catch (error) {
      if (!attempted || !refusal || error !== refusal) throw error;
      result = "decode_failed";
    }
    outcomes.push({
      transaction,
      format,
      bytes,
      result,
      wireSha256: createHash("sha256").update(input).digest("hex"),
    });
  }
  return outcomes;
}

const outcomes = await replay(code.toString(), VersionedTransaction);
const record = {
  repo,
  commit,
  path,
  sha256,
  sdk,
  version,
  method: "JupiterService.getJupiterSwapTx",
  outcomes,
};
const file = new URL("../../data/allbridge-reader.json", import.meta.url);
if (values.record && !values.compare) {
  writeFileSync(
    file,
    JSON.stringify({ ...record, testedAt: new Date().toISOString() }, null, 2) +
      "\n",
  );
} else {
  const { testedAt, ...saved } = JSON.parse(readFileSync(file));
  assert.deepEqual(
    record,
    saved,
    "Reader outcomes changed. Review before publishing.",
  );
}
let report = record;
if (values.compare) {
  const requirePreview = createRequire(
    new URL("../js/package.json", import.meta.url),
  );
  const preview = requirePreview("web3js-experimental");
  const pkg = JSON.parse(
    readFileSync(
      new URL(
        "../js/node_modules/web3js-experimental/package.json",
        import.meta.url,
      ),
    ),
  );
  assert.equal(pkg.name, sdk);
  assert.match(pkg.version, /-experimental-/);
  const { outcomes: locked, version: baseline, ...identity } = record;
  report = {
    ...identity,
    variants: [
      { id: "locked", version: baseline, outcomes: locked },
      {
        id: "preview",
        version: pkg.version,
        outcomes: await replay(code.toString(), preview.VersionedTransaction),
      },
      {
        id: "adapted",
        version: pkg.version,
        outcomes: await replay(
          adapt(code.toString()),
          preview.VersionedTransaction,
          preview.TransactionV2,
        ),
      },
    ],
  };
  const comparison = new URL(
    "../../data/allbridge-comparison.json",
    import.meta.url,
  );
  if (values.record) {
    writeFileSync(
      comparison,
      JSON.stringify(
        { ...report, testedAt: new Date().toISOString() },
        null,
        2,
      ) + "\n",
    );
  } else {
    const { testedAt, ...saved } = JSON.parse(readFileSync(comparison));
    assert.deepEqual(
      report,
      saved,
      "Reader comparison changed. Review before publishing.",
    );
  }
}
if (values.json) console.log(JSON.stringify(report));
else if (values.compare)
  console.table(
    report.variants.map(({ id, version, outcomes }) => ({
      id,
      version,
      exact: outcomes.filter((o) => o.result === "roundtrip").length,
      total: outcomes.length,
    })),
  );
else
  console.table(
    outcomes.map(({ format, bytes, result }) => ({ format, bytes, result })),
  );
