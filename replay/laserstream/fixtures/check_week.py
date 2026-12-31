"""Recompute 17 modeled cap counts on three preselected blocks per sampled day."""

import argparse
import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

REPLAY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPLAY))
import blocks


def selection(tx, result):
    raw = base64.b64decode(tx["transaction"][0])
    sig = raw[-64 * result[3] :][:64] if result[1] == 1 else raw[1:65]
    value = 2166136261
    for char in blocks.b58encode(sig):
        value = ((value ^ ord(char)) * 16777619) & 0xFFFFFFFF
    return value % 100


def verify_packing(slot, rows, scenarios):
    if [s["adoption"] for s in scenarios] != [10, 25, 50, 100]:
        raise ValueError(f"Unexpected adoption levels at {slot}")
    for scenario in scenarios:
        sizes = [
            (pq if bucket < scenario["adoption"] else original, cu)
            for bucket, original, pq, cu in rows
        ]
        for cap, suffix in [(8192, "8"), (12288, "12")]:
            packed = used = cost = oversize = byte_limit = cu_limit = 0
            for size, cu in sizes:
                if size > cap:
                    oversize += 1
                elif cost + cu > 100_000_000:
                    cu_limit += 1
                elif used + size + 56 > 5 * 1024**2:
                    byte_limit += 1
                else:
                    packed += 1
                    used += size + 56
                    cost += cu
            actual = [scenario["over" + str(cap)]] + [
                scenario[key + suffix]
                for key in (
                    "packed",
                    "packedBytes",
                    "packedCu",
                    "byteLimited",
                    "cuLimited",
                )
            ]
            if actual != [oversize, packed, used, cost, byte_limit, cu_limit]:
                raise ValueError(
                    f"Packing mismatch at {slot}, {cap} bytes, {scenario['adoption']}%"
                )


def compare(slot, row):
    body = blocks.rpc("getBlock", [slot, blocks.OPTS])
    if not body.get("result"):
        raise ValueError(f"Missing finalized slot {slot}")
    curve = [0] * 17
    measured = 0
    rows = []
    for i, tx in enumerate(body["result"]["transactions"]):
        result = blocks.measure(0, i, tx)
        if result is None:
            continue
        size = result[7] + result[3] * blocks.SLOTS["ml_dsa_44"]
        rows.append(
            (selection(tx, result), result[2], size, tx["meta"]["computeUnitsConsumed"])
        )
        for j in range(len(curve)):
            curve[j] += int(size > 8192 + j * 512)
        measured += 1
    if row["unencodable"] or measured != row["nonVotes"] or curve != row["curve"]:
        raise ValueError(f"Wire model disagreement or missing evidence at slot {slot}")
    verify_packing(slot, rows, row["packing"])
    return measured


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start")
    parser.add_argument(
        "--capacity",
        action="store_true",
        help="Also check up to 50 budget-constrained slots",
    )
    args = parser.parse_args()
    from datetime import date

    start = date.fromisoformat(args.start).isoformat()
    directory = REPLAY / "laserstream" / "out" / ("week-" + start)
    bounds = json.loads((directory / "plan.json").read_text())
    if len(bounds) != 8:
        raise ValueError("Expected eight UTC boundaries")
    blocks.RPC = "https://mainnet.helius-rpc.com/?api-key=" + quote(
        os.environ["HELIUS_API_KEY"], safe=""
    )
    checked = set()
    count = total = 0
    for lo, hi in zip(bounds, bounds[1:]):
        for interval in (2, 722, 1437):
            slot = lo + ((2 * interval + 1) * (hi - lo)) // 2880
            row = json.loads((directory / f"{slot}.json").read_text())
            if row["slot"] != slot or row.get("unavailable"):
                raise ValueError(f"Unavailable validation slot {slot}")
            total += compare(slot, row)
            checked.add(slot)
    if args.capacity:
        for path in sorted(directory.glob("[0-9]*.json")):
            row = json.loads(path.read_text())
            slot = int(path.stem)
            if slot in checked or row.get("unavailable"):
                continue
            if row["slot"] != slot:
                raise ValueError("Slot identity mismatch")
            if any(
                s[k]
                for s in row["packing"]
                for k in ("byteLimited8", "byteLimited12", "cuLimited8", "cuLimited12")
            ):
                total += compare(slot, row)
                count += 1
                if count == 50:
                    break
    print(
        f"Matched {len(checked) + count} finalized blocks, {total} non-vote transactions, 17 caps and 4 packing levels per block"
    )


if __name__ == "__main__":
    main()
