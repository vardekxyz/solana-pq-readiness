"""Reproduce the fixed Token-2022 slot distribution from a local LaserStream journal."""

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

FIRST, LAST = 486298511, 486439999


def summarize(rows):
    histogram = Counter()
    measured = over = token_measured = token_over = 0
    previous = None
    for row in rows:
        slot = row["slot"]
        if previous is not None and slot <= previous:
            raise ValueError("expected unique ascending slots")
        previous = slot
        token = row["programs"].get("Token-2022", {"measured": 0, "over12288": 0})
        n, k = token["measured"], token["over12288"]
        total, oversized = row["measured"], row["over12288"]
        if not (0 <= k <= n <= total and 0 <= oversized - k <= total - n):
            raise ValueError("inconsistent Token-2022 counts")
        measured += total
        over += oversized
        token_measured += n
        token_over += k
        histogram[k] += 1
    return {
        "blocks": histogram.total(),
        "measured": measured,
        "over12288": over,
        "tokenMeasured": token_measured,
        "tokenOver12288": token_over,
        "blocksByOverflowCount": sorted(histogram.items()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    db = sqlite3.connect(args.journal.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        def rows():
            for slot, raw in db.execute(
                "SELECT slot, result FROM slots WHERE slot BETWEEN ? AND ? ORDER BY slot",
                (FIRST, LAST),
            ):
                row = json.loads(raw)
                if slot != row["slot"]:
                    raise ValueError("journal slot mismatch")
                yield row

        totals = summarize(rows())
    finally:
        db.close()
    if [totals[k] for k in ("blocks", "measured", "over12288", "tokenMeasured", "tokenOver12288")] != [
        122430, 52517411, 209170, 2438106, 137202
    ]:
        raise ValueError("journal does not match the published sample at 22e6c9e")
    print(json.dumps({
        "schemaVersion": 1,
        "firstSlot": FIRST,
        "lastSlot": LAST,
        "sampleCommit": "22e6c9e",
        "source": "Helius LaserStream",
        "scope": "Modeled wires over 12 KiB with a direct Token-2022 instruction. Each pair gives the number of such wires per block and the number of sampled blocks at that count.",
        **totals,
    }, separators=(",", ":")))


if __name__ == "__main__":
    main()
