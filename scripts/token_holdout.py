"""Reproduce the volume-selected Token-2022 holdout from a local LaserStream journal."""

import argparse
import hashlib
import json
import math
import sqlite3
import statistics
from pathlib import Path

FIRST, LAST = 486440000, 486454999
INPUT_SHA256 = "f04daba5656d0de87ea764b28fc55850374a721585328899ccf03c25e0cc508a"
BINS = (0, 1, 10, 50, 100, 168)


def direct(row):
    return row["programs"].get("Token-2022", {"measured": 0, "over12288": 0})


def validate(row):
    token = direct(row)
    n, k = token["measured"], token["over12288"]
    total, over = row["measured"], row["over12288"]
    values = (row["slot"], row["nonVotes"], row["observedCu"], n, k, total, over)
    if any(type(x) is not int or x < 0 for x in values):
        raise ValueError("invalid block measurement")
    if not (k <= n <= total <= row["nonVotes"] and 0 <= over - k <= total - n):
        raise ValueError("inconsistent attribution counts")


def summarize(rows):
    return {
        "blocks": len(rows),
        "measured": sum(direct(row)["measured"] for row in rows),
        "over12288": sum(direct(row)["over12288"] for row in rows),
    }


def select_pairs(rows, count, *, distances=None):
    # Only the three workload features and slot IDs enter the matching step.
    features = {
        row["slot"]: (direct(row)["measured"], row["nonVotes"], row["observedCu"])
        for row in rows
    }
    if len(features) != len(rows) or count < 1 or len(rows) < 2 * count:
        raise ValueError("need distinct slots for both groups")
    span = max(features) - min(features)
    top = sorted(features, key=lambda s: (-features[s][0], s))[:count]
    available = set(features).difference(top)
    logs = {s: tuple(map(math.log1p, values)) for s, values in features.items()}
    sd = [statistics.pstdev(col) or 1 for col in zip(*logs.values())]
    pairs = []
    for slot in top:
        def distance(other):
            return sum(((a - b) / d) ** 2 for a, b, d in zip(logs[slot], logs[other], sd)) + (
                (slot - other) / span
            ) ** 2

        peer = min(available, key=lambda s: (distance(s), s))
        if distances is not None:
            distances.append(round(math.sqrt(distance(peer)), 6))
        available.remove(peer)
        pairs.append((slot, peer))
    return pairs


def report(rows):
    if [r["slot"] for r in rows] != list(range(FIRST, LAST + 1)):
        raise ValueError("expected every slot in the fixed holdout exactly once, in order")
    for row in rows:
        validate(row)
    distances = []
    pairs = select_pairs(rows, 10, distances=distances)
    by_slot = {r["slot"]: r for r in rows}

    def public(slot):
        row = by_slot[slot]
        return {"slot": slot, "nonVotes": row["nonVotes"], "observedCu": row["observedCu"],
                "measured": direct(row)["measured"], "over12288": direct(row)["over12288"]}

    matches = [{"top": public(s), "peer": public(t), "distance": d}
               for (s, t), d in zip(pairs, distances, strict=True)]
    gaps = {key: max(abs(m["top"][key] - m["peer"][key]) for m in matches)
            for key in ("measured", "nonVotes", "observedCu", "slot")}
    bins = {low: [] for low in BINS}
    for row in rows:
        bins[max(low for low in BINS if direct(row)["measured"] >= low)].append(row)
    return {
        "schemaVersion": 1,
        "source": "Helius LaserStream",
        "firstSlot": FIRST,
        "lastSlot": LAST,
        "scope": "Direct Token-2022 transactions above a modeled 12,288 bytes when all signers use ML-DSA-44.",
        "method": "Top ten by direct transaction count. In descending order choose the nearest unused remaining block by Euclidean distance on population-standardized log1p direct count, non-votes and observed CU plus slot divided by the slot span. Lower slot wins ties. No overflow measure enters selection.",
        "all": summarize(rows),
        "top": summarize([by_slot[s] for s, _ in pairs]),
        "peers": summarize([by_slot[t] for _, t in pairs]),
        "pairs": matches,
        "maxAbsoluteGaps": gaps,
        "bins": [{"minimum": low, **summarize(group)} for low, group in bins.items()],
    }


def frozen_report(rows):
    result = report(rows)
    digest = hashlib.sha256()
    for row in rows:
        token = direct(row)
        values = (row["slot"], row["nonVotes"], row["observedCu"], row["measured"],
                  row["over12288"], token["measured"], token["over12288"])
        digest.update((",".join(map(str, values)) + "\n").encode())
    if digest.hexdigest() != INPUT_SHA256 or result["all"] != {
        "blocks": 15000, "measured": 236586, "over12288": 10023
    }:
        raise ValueError("holdout measurements differ from the frozen sample")
    return {**result, "inputSha256": INPUT_SHA256}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    db = sqlite3.connect(args.journal.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = []
        for slot, raw in db.execute(
            "SELECT slot, result FROM slots WHERE slot BETWEEN ? AND ? ORDER BY slot", (FIRST, LAST)
        ):
            row = json.loads(raw)
            if row["slot"] != slot:
                raise ValueError("journal slot mismatch")
            rows.append(row)
    finally:
        db.close()
    print(json.dumps(frozen_report(rows), indent=2))


if __name__ == "__main__":
    main()
