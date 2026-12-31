#!/usr/bin/env python3
"""Summarize a paired, private Token-2022 sample without exporting its rows.

This is a descriptive cohort comparison.  It cannot identify a program change
or a causal source of a size change.  The caller supplies already-fetched block
summaries; this script makes no network requests.
"""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

TOKEN = "Token-2022"
PUMP = "Pump.fun"
EARLY = (486352458, 486357457)
LATE = (486377474, 486382481)
WINDOWS = {"early": EARLY, "late": LATE}
MIN_MATCHED = 10


def rate(over, total):
    return None if not total else over / total


def bucket_signers(value):
    return str(value) if value < 4 else "4+"


def first_tag(row):
    return f"{row['tags'][0][0]}:{row['tags'][0][1]}"


def checked_row(row):
    required = {
        "signers", "version", "oneOffSigners", "unfundedSigners",
        "messageBytes", "altAddressesInlined", "succeeded", "programs",
        "tags", "bytes",
    }
    if set(row) != required:
        raise ValueError("unexpected row shape")
    if (
        not isinstance(row["signers"], int) or row["signers"] < 1
        or type(row["version"]) is bool or row["version"] not in ("legacy", 0, 1)
        or not isinstance(row["succeeded"], bool)
        or not isinstance(row["bytes"], int) or row["bytes"] <= 0
        or not all(isinstance(row[name], int) and row[name] >= 0 for name in ("oneOffSigners", "unfundedSigners", "altAddressesInlined"))
        or row["messageBytes"] is not None and (not isinstance(row["messageBytes"], int) or row["messageBytes"] < 0)
        or not isinstance(row["programs"], list)
        or len(set(row["programs"])) != len(row["programs"])
        or not all(isinstance(value, str) for value in row["programs"])
        or not isinstance(row["tags"], list)
    ):
        raise ValueError("invalid row")
    for tag in row["tags"]:
        if (
            not isinstance(tag, list) or len(tag) != 2
            or not all(isinstance(value, int) for value in tag)
            or tag[0] < 0 or tag[1] < -1
        ):
            raise ValueError("invalid Token-2022 tag")
    if row["tags"] != sorted(row["tags"]) or len({tag[0] for tag in row["tags"]}) != len(row["tags"]):
        raise ValueError("Token-2022 tags must be ordered by unique instruction index")
    if row["tags"] and TOKEN not in row["programs"]:
        raise ValueError("Token-2022 tag without direct invocation")
    if TOKEN in row["programs"] and not row["tags"]:
        raise ValueError("direct Token-2022 invocation without tag")
    return row


def load(input_dir, pins=None, *, include_slot=False):
    slots = json.loads((input_dir / "slots.json").read_text())
    if not isinstance(slots, list) or len(slots) != 200 or len(set(slots)) != 200:
        raise ValueError("expected 200 unique fixed slots")
    if pins is not None and slots != list(pins):
        raise ValueError("slot order differs from frozen sample")
    grouped = {name: [] for name in WINDOWS}
    hashes = []
    for slot in slots:
        if not isinstance(slot, int):
            raise ValueError("slot must be an integer")
        memberships = [name for name, (lo, hi) in WINDOWS.items() if lo <= slot <= hi]
        if len(memberships) != 1:
            raise ValueError("slot outside paired windows")
        raw = (input_dir / f"{slot}.json").read_bytes()
        if pins is not None and hashlib.sha256(raw).hexdigest() != pins[slot]:
            raise ValueError(f"changed sample for slot {slot}")
        payload = json.loads(raw)
        if payload.get("slot") != slot or not isinstance(payload.get("hash"), str) or not payload["hash"]:
            raise ValueError("slot identity or block hash mismatch")
        hashes.append(payload["hash"])
        rows = payload.get("rows")
        if not isinstance(rows, list):
            raise ValueError("rows missing")
        for row in rows:
            checked_row(row)
            grouped[memberships[0]].append(dict(row, slot=slot) if include_slot else row)
    for name in grouped:
        window_slots = [slot for slot in slots if WINDOWS[name][0] <= slot <= WINDOWS[name][1]]
        if len(window_slots) != 100 or window_slots != sorted(window_slots):
            raise ValueError("expected 100 ordered slots in each window")
    if len(set(hashes)) != len(hashes):
        raise ValueError("duplicate block hash")
    return grouped, slots, hashes


def classify(row):
    direct = TOKEN in row["programs"]
    return {
        "all": True,
        "direct_token": direct,
        "non_direct_token": not direct,
        "pump_excluding_token": PUMP in row["programs"] and not direct,
        "succeeded" if row["succeeded"] else "failed": True,
        "signers_" + bucket_signers(row["signers"]): True,
        "direct_token_first_burn": direct and row["tags"][0][1] == 8,
        "direct_token_first_burn_four_signers": direct and row["tags"][0][1] == 8 and row["signers"] == 4,
        "direct_token_other_shapes": direct and not (row["tags"][0][1] == 8 and row["signers"] == 4),
        "direct_token_overlap": direct and len(row["programs"]) > 1,
    }


def counts(rows):
    output = defaultdict(Counter)
    for row in rows:
        for name, include in classify(row).items():
            output[name]["count"] += int(include)
            output[name]["over12288"] += int(include and row["bytes"] > 12288)
    return {
        name: {"count": values["count"], "over12288": values["over12288"], "rate": rate(values["over12288"], values["count"])}
        for name, values in sorted(output.items())
    }


def strata(rows, detailed):
    output = defaultdict(Counter)
    for row in rows:
        if TOKEN not in row["programs"]:
            continue
        key = (row["signers"], str(row["version"]), row["succeeded"])
        if detailed:
            key += (first_tag(row),)
        output[key]["count"] += 1
        output[key]["over12288"] += row["bytes"] > 12288
    return output


def matched(early, late, detailed):
    left, right = strata(early, detailed), strata(late, detailed)
    cells, weight, left_rate, right_rate = [], 0, 0, 0
    for key in sorted(set(left) | set(right), key=repr):
        a, b = left[key], right[key]
        if min(a["count"], b["count"]) < MIN_MATCHED:
            continue
        w = min(a["count"], b["count"])
        weight += w
        left_rate += w * rate(a["over12288"], a["count"])
        right_rate += w * rate(b["over12288"], b["count"])
        cells.append({"stratum": list(key), "early": dict(a), "late": dict(b), "weight": w})
    all_early, all_late = sum(left[key]["count"] for key in left), sum(right[key]["count"] for key in right)
    return {
        "minimum_per_side": MIN_MATCHED,
        "matched_mass": weight,
        "early_direct_token_rows": all_early,
        "late_direct_token_rows": all_late,
        "early_matched_share": rate(weight, all_early),
        "late_matched_share": rate(weight, all_late),
        "weighted_early_rate": rate(left_rate, weight),
        "weighted_late_rate": rate(right_rate, weight),
        "weighted_rate_difference": rate(right_rate - left_rate, weight),
        "cells": cells,
    }


def study(input_dir, pins=None):
    windows, slots, hashes = load(input_dir, pins)
    return {
        "schemaVersion": 1,
        "scope": "Offline paired direct-invocation cohort description. No causal program attribution.",
        "sample": {
            "slotListSha256": hashlib.sha256(json.dumps(slots).encode()).hexdigest(),
            "blockHashListSha256": hashlib.sha256(json.dumps(hashes).encode()).hexdigest(),
            "sampledBlocks": len(slots),
        },
        "windows": {name: {"slots": list(WINDOWS[name]), "sampledBlocks": 100, "rows": counts(windows[name])} for name in WINDOWS},
        "matchedDirectToken": {
            "signerVersionOutcome": matched(windows["early"], windows["late"], False),
            "signerVersionOutcomeAndFirstTokenInstruction": matched(windows["early"], windows["late"], True),
        },
        "limitations": [
            "Sampled blocks are fixed positions, not a random sample of all mainnet blocks.",
            "A transaction may invoke more than one tracked program; overlap is reported.",
            "Instruction tags are bounded discriminants, not raw instruction data.",
            "Matched rates describe the sampled transaction mix and do not establish a program regression or causal instruction effect.",
        ],
    }


def frozen_manifest():
    path = Path(__file__).resolve().parents[1] / "replay/laserstream/fixtures/token-slots.json"
    manifest = path.read_bytes().strip()
    if hashlib.sha256(manifest).hexdigest() != "06b0fdbbc876d2fb26fe9d9e2dc9cd5af9f0f86fccbdab7a3bd0477476a64a02":
        raise ValueError("changed frozen manifest")
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = frozen_manifest()
    result = study(args.input_dir, dict(json.loads(manifest)))
    result["sample"]["manifestSha256"] = hashlib.sha256(manifest).hexdigest()
    with args.output.open("x") as target:
        json.dump(result, target, indent=2, sort_keys=True)
        target.write("\n")


if __name__ == "__main__":
    main()
