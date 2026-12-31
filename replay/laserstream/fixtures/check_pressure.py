"""Reconcile fee exclusions offline and optionally re-fetch a bounded RPC sample."""

import base64
import json
import os
import sys
from pathlib import Path
from urllib.parse import quote

from check_week import blocks, selection
from fees import VERIFY_UNITS

CACHE = Path("out/forensics-v1")
TOKEN = blocks.b58decode(blocks.PROGRAMS["Token-2022"][0])


def verify_slot(record):
    slot = record["slot"]
    block = blocks.rpc("getBlock", [slot, blocks.OPTS])["result"]
    over, fees = [], []
    for i, tx in enumerate(block["transactions"]):
        row = blocks.measure(0, i, tx)
        if row is None:
            continue
        size = row[7] + row[3] * 3734
        if not record["fees"] and size <= 12288:
            continue
        raw = base64.b64decode(tx["transaction"][0])
        decoded = blocks.decode_wire_transaction(raw, tx.get("version"))
        meta = tx["meta"]
        loaded = meta.get("loadedAddresses") or {}
        keys = decoded["static_keys"] + [
            blocks.b58decode(k)
            for section in ("writable", "readonly")
            for k in loaded.get(section, [])
        ]
        charged, creates = row[3], 0
        created, mint, tags = set(), set(), []
        for ix in decoded["instructions"]:
            pid = keys[ix["program_id_index"]]
            accounts = ix["account_indexes"]
            data = ix["data"]
            if pid in VERIFY_UNITS and data:
                charged += data[0]
            if pid == TOKEN:
                tags.append(data[0] if data else -1)
                if tags[-1] in (0, 20):
                    mint.add(accounts[0])
            if pid == bytes(32) and len(data) == 52 and data[:4] == bytes(4):
                creates += 1
                dest = accounts[1]
                if (0 < dest < row[3] and meta["preBalances"][dest] == 0
                        and meta["postBalances"][dest] > 0):
                    created.add(dest)
        if record["fees"]:
            fees.append(dict(bucket=selection(tx, row), originalBytes=row[2],
                             pqBytes=size, cu=meta["computeUnitsConsumed"],
                             fee=meta["fee"], signatures=charged))
        if size > 12288:
            over.append(dict(signers=row[3], pqBytes=size, success=bool(row[8]),
                             createCalls=creates, created=len(created),
                             createdMint=len(mint & created), oneOff=row[4],
                             tokenTags=tags, alt=decoded["alt_resolved_accounts"],
                             instructions=row[6]))
    if over != record["overs"] or fees != record["fees"]:
        raise ValueError(f"Evidence mismatch at {slot}")
    return len(over), len(fees)


def replay(sample, report):
    for result in report["scenarios"]:
        revenue = used = packed = count = 0
        losses = dict(overCap=0, cuLimited=0, byteLimited=0)
        for block in sample:
            space, compute = 5242880, 100000000
            for row in block["fees"]:
                size = row["pqBytes" if row["bucket"] < result["adoption"] else "originalBytes"]
                value = row["fee"] - 2500 * row["signatures"]
                if size > result["cap"]:
                    losses["overCap"] += value
                elif row["cu"] > compute:
                    losses["cuLimited"] += value
                elif size + 56 > space:
                    losses["byteLimited"] += value
                else:
                    space -= size + 56
                    compute -= row["cu"]
                    count += 1
                    revenue += value
                    packed += size + 56
                    used += row["cu"]
        if [count, revenue, packed, used, losses] != [
            result[k] for k in ("packed", "leaderLamports", "packedBytes", "packedCu", "excludedLamports")
        ]:
            raise ValueError("Fee density mismatch")


if __name__ == "__main__":
    records = [json.loads(p.read_bytes()) for p in sorted(CACHE.glob("*.json"))]
    paid = [r for r in records if r["fees"]]
    if sys.argv[1:] == ["--rpc"]:
        blocks.RPC = "https://mainnet.helius-rpc.com/?api-key=" + quote(
            os.environ["HELIUS_API_KEY"], safe=""
        )
        selected = [r for r in paid if r["weekly"]] + paid[-1000::200]
        for key in ("created", "createdMint", "signers", "oneOff"):
            selected.append(max((r for r in records if r["weekly"] and r["overs"]),
                                key=lambda r: max(t[key] for t in r["overs"])))
        unique = {r["slot"]: r for r in selected}
        results = [verify_slot(r) for r in unique.values()]
        print("Matched RPC blocks, overflow rows, fee rows:", len(unique), *map(sum, zip(*results)))
    elif not sys.argv[1:]:
        data = json.loads(Path("out/wire-pressure.json").read_bytes())
        if len(paid) != 1009:
            raise ValueError("Missing fee blocks")
        for group in ("stream", "constrained"):
            replay([r for r in paid if r["weekly"] == (group == "constrained")], data[group])
        print("Matched fee replay across both samples and all 16 scenarios")
    else:
        raise SystemExit("Pass --rpc for the live spot check or no options for offline verification")
