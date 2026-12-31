"""Measure single-block sensitivity in three frozen direct Token-2022 samples."""

import argparse
import json
from collections import Counter
from pathlib import Path

from scripts import token_cohorts as paired
from scripts import token_third_window as third


def summarize(slots, rows):
    direct, over, shape = Counter(), Counter(), Counter()
    for row in rows:
        slot = row["slot"]
        if not row["tags"]:
            continue
        direct[slot] += 1
        if row["bytes"] > third.CAP:
            over[slot] += 1
            if paired.classify(row)["direct_token_first_burn_four_signers"]:
                shape[slot] += 1

    n, k = direct.total(), over.total()
    if len(direct) < 2:
        raise ValueError("removing one block could leave no direct transactions")
    rates = [(k - over[s]) / (n - direct[s]) for s in slots]
    ranked = sorted(over.values(), reverse=True)
    return {
        "sampledBlocks": len(slots),
        "direct": n,
        "over12288": k,
        "overflowRate": k / n,
        "overflowsInTopBlocks": {str(m): sum(ranked[:m]) for m in (1, 5, 10)},
        "fourSignerFirstBurnOverflows": shape.total(),
        "blocksWithShapeOverflow": len(shape),
        "leaveOneBlockOutRate": {"min": min(rates), "max": max(rates)},
    }


def study(paired_dir, third_dir):
    pins = dict(json.loads(paired.frozen_manifest()))
    windows, slots, _ = paired.load(paired_dir, pins, include_slot=True)
    manifest = Path(__file__).resolve().parents[1] / "replay/laserstream/fixtures/token-third-slots.json"
    raw, rows, _ = third.load(manifest, third_dir)
    samples = {
        name: summarize([slot for slot in slots if lo <= slot <= hi], windows[name])
        for name, (lo, hi) in paired.WINDOWS.items()
    }
    samples["third"] = summarize([slot for slot, _ in json.loads(raw)], rows)
    return {
        "schemaVersion": 1,
        "scope": "Fixed samples of direct Token-2022 calls. Omission ranges are descriptive, not confidence intervals.",
        "samples": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paired-dir", type=Path, required=True)
    parser.add_argument("--third-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = study(args.paired_dir, args.third_dir)
    with args.output.open("x") as target:
        json.dump(result, target, indent=2, sort_keys=True)
        target.write("\n")
