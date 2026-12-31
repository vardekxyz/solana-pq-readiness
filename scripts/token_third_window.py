#!/usr/bin/env python3
"""Summarize a fixed third Token-2022 window without exporting row data."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    from token_cohorts import TOKEN, checked_row
else:
    from scripts.token_cohorts import TOKEN, checked_row

SLOT_BYTES = 3734
CAP = 12288
FIRST_SLOT, LAST_SLOT = 486382482, 486387485
MANIFEST_SHA256 = "f1f5b1719f03abf25cbc7fb87526a9da4dceb0387c2323ccf0b976b44dec2138"


def load(manifest_path, input_dir):
    manifest_raw = manifest_path.read_bytes().strip()
    if hashlib.sha256(manifest_raw).hexdigest() != MANIFEST_SHA256:
        raise ValueError("frozen manifest digest mismatch")
    manifest = json.loads(manifest_raw)
    if not isinstance(manifest, list) or len(manifest) != 100:
        raise ValueError("expected 100 frozen slots")
    pins = dict(manifest)
    if len(pins) != 100 or any(type(slot) is not int or not isinstance(digest, str) or len(digest) != 64 for slot, digest in manifest):
        raise ValueError("invalid frozen manifest")
    rows, shape_slots = [], set()
    for slot, digest in manifest:
        if not FIRST_SLOT <= slot <= LAST_SLOT:
            raise ValueError("slot outside third window")
        raw = (input_dir / f"{slot}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("derived artifact digest mismatch")
        payload = json.loads(raw)
        if payload.get("slot") != slot or not isinstance(payload.get("hash"), str):
            raise ValueError("slot identity mismatch")
        if not isinstance(payload.get("rows"), list):
            raise ValueError("rows missing")
        for row in payload["rows"]:
            checked_row(row)
            row = dict(row, slot=slot)
            rows.append(row)
            if row["tags"] and row["tags"][0][1] == 8 and row["signers"] == 4:
                shape_slots.add(slot)
    return manifest_raw, rows, shape_slots


def summary(manifest_path, input_dir):
    raw, rows, shape_slots = load(manifest_path, input_dir)
    token = [row for row in rows if row["tags"]]
    shape = [row for row in token if row["tags"][0][1] == 8 and row["signers"] == 4]
    def counts(values):
        return {"measured": len(values), "over12288": sum(row["bytes"] > CAP for row in values)}
    return {
        "schemaVersion": 1,
        "scope": "Retrospective fixed-window direct-invocation description. No causal program attribution.",
        "window": {"firstSlot": FIRST_SLOT, "lastSlot": LAST_SLOT, "sampledBlocks": 100, "manifestSha256": MANIFEST_SHA256},
        "all": counts(rows),
        "directToken2022": counts(token),
        "fourSignerFirstBurn": {
            **counts(shape),
            "blocks": len(shape_slots),
            "successful": sum(row["succeeded"] for row in shape),
            "version": dict(Counter(str(row["version"]) for row in shape)),
            "oneOffSigners": dict(Counter(str(row["oneOffSigners"]) for row in shape)),
            "unfundedSigners": dict(Counter(str(row["unfundedSigners"]) for row in shape)),
            "altAddressesInlined": dict(Counter(str(row["altAddressesInlined"]) for row in shape)),
            "wireBytes": {"min": min(row["bytes"] for row in shape), "max": max(row["bytes"] for row in shape)},
            "oneSlotReductionWouldFit": sum(row["bytes"] - SLOT_BYTES <= CAP for row in shape),
        },
        "limitations": [
            "The sample is fixed after earlier findings and uses the same provider for RPC and stream observations.",
            "A byte-only one-slot reduction does not identify a removable signer or safe PDA substitution.",
            "The first instruction tag is a bounded discriminator, not a complete semantic instruction parser.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[1] / "replay/laserstream/fixtures/token-third-slots.json"
    result = summary(manifest, args.input_dir)
    with args.output.open("x") as output:
        json.dump(result, output, indent=2, sort_keys=True)
        output.write("\n")


if __name__ == "__main__":
    main()
