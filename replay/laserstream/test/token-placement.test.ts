import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { capacity, placement } from "../src/token-placement.ts";

function ix(tag: number, length: number, index: number) {
  const data = new Uint8Array(length);
  data[0] = tag;
  return { programIdIndex: 9, accountIndexes: [4, 5, index, 2], data };
}

test("count each signed authority once and separate the payer from non-payers", () => {
  assert.deepEqual(
    placement(4, [ix(8, 9, 0), ix(9, 1, 1), ix(15, 10, 1), ix(8, 9, 4)]),
    { matched: true, payer: true, nonPayers: 1 },
  );
  assert.deepEqual(placement(4, [ix(8, 9, 6)]), {
    matched: true,
    payer: false,
    nonPayers: 0,
  });
  assert.deepEqual(
    placement(4, [
      ix(8, 8, 1),
      ix(15, 9, 1),
      ix(9, 2, 1),
      ix(12, 10, 0),
      { ...ix(8, 9, 1), accountIndexes: [0, 1] },
    ]),
    { matched: false, payer: false, nonPayers: 0 },
  );
});

test("capacity includes all remaining Ed25519 signatures at both boundaries", () => {
  for (const [limit, pq] of [
    [8192, 2],
    [12288, 3],
  ] as const) {
    const message = limit - pq * 3734 - (4 - pq) * 65;
    assert.equal(capacity(message, 4, limit), pq);
    assert.equal(capacity(message + 1, 4, limit), pq - 1);
  }
  assert.equal(capacity(8192 - 65, 1, 8192), 0);
  assert.equal(capacity(8192, 1, 8192), null);
});

test("four groups and signer buckets reconcile with the pinned placement report", () => {
  const data = JSON.parse(
    readFileSync(new URL("../token-placement.json", import.meta.url), "utf8"),
  );
  assert.deepEqual(data.total.capacity8, [0, 549, 22]);
  assert.deepEqual(data.total.capacity12, [0, 0, 15, 556]);
  assert.equal(data.total.allNonPayersInAuthorityPosition, 539);
  for (const rows of [
    [data.earlier.top, data.earlier.peer, data.later.top, data.later.peer],
    [
      ...Object.values(data.earlier.bySigners),
      ...Object.values(data.later.bySigners),
    ],
  ]) {
    for (const [key, value] of Object.entries(data.total)) {
      if (Array.isArray(value))
        value.forEach((v, i) =>
          assert.equal(
            rows.reduce((n, r) => n + r[key][i], 0),
            v,
          ),
        );
      else
        assert.equal(
          rows.reduce((n, r) => n + r[key], 0),
          value,
        );
    }
  }
});
