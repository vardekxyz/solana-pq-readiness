#!/usr/bin/env python3
"""Replay the frozen fee study under explicit per-block orderings.

This tool reads a caller-supplied directory of the private, already-fetched fee
rows. It never fetches RPC data and it deliberately does not write those rows
to the repository. The public fee-stress report supplies the selected slots and
the observed-order values used for reconciliation.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterable

CAPS = (8192, 12288)
ADOPTIONS = (10, 25, 50, 100)
BYTE_LIMIT = 5 * 2**20
CU_LIMIT = 100_000_000
ENTRY_BYTES = 56
LEADER_BASE_FEE_PER_SIGNATURE = 2500


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as source:
        return json.load(source)


def leader_proxy(row: dict[str, int]) -> int:
    return max(0, row["fee"] - LEADER_BASE_FEE_PER_SIGNATURE * row["signatures"])


def pack(rows: Iterable[dict[str, int]], cap: int, adoption: int) -> dict[str, int]:
    """Pack one block in the supplied order using the frozen fee-study model."""
    packed = packed_bytes = packed_cu = leader_lamports = 0
    for row in rows:
        wire = row["pqBytes"] if row["bucket"] < adoption else row["originalBytes"]
        if wire > cap or packed_cu + row["cu"] > CU_LIMIT:
            continue
        size = wire + ENTRY_BYTES
        if packed_bytes + size > BYTE_LIMIT:
            continue
        packed += 1
        packed_bytes += size
        packed_cu += row["cu"]
        leader_lamports += leader_proxy(row)
    return {"packed": packed, "leaderLamports": leader_lamports}


def reorder(rows: list[dict[str, int]], ordering: str) -> list[dict[str, int]]:
    if ordering == "observed":
        return rows
    if ordering == "reverse":
        return list(reversed(rows))
    if ordering == "leader-proxy-descending":
        # Python's stable sort retains observed order for equal fee proxies.
        return sorted(rows, key=leader_proxy, reverse=True)
    raise ValueError(f"Unknown ordering: {ordering}")


def validate_row(row: dict[str, Any]) -> dict[str, int]:
    required = ("bucket", "originalBytes", "pqBytes", "cu", "fee", "signatures")
    if set(row) != set(required):
        raise ValueError("Unexpected fee row shape")
    values = {key: row[key] for key in required}
    if any(type(value) is not int for value in values.values()):
        raise ValueError("Fee row must use integer fields")
    if (
        not 0 <= values["bucket"] < 100
        or values["originalBytes"] <= 0
        or values["pqBytes"] <= 0
        or min(values["cu"], values["fee"], values["signatures"]) < 0
    ):
        raise ValueError("Invalid fee row")
    return values


def study(reference: dict[str, Any], input_dir: Path) -> dict[str, Any]:
    slots = reference.get("perSlot")
    if not isinstance(slots, list) or not slots:
        raise ValueError("Reference has no per-slot study")
    if reference.get("blocks") != len(slots):
        raise ValueError("Reference block count differs from per-slot study")
    seen: set[int] = set()
    values: dict[str, dict[str, dict[str, int]]] = {
        ordering: {
            str(adoption): {"packedDelta": 0, "leaderLamportsDelta": 0}
            for adoption in ADOPTIONS
        }
        for ordering in ("observed", "leader-proxy-descending", "reverse")
    }
    checked_pairs = 0
    checked_rows = 0
    for slot_report in slots:
        slot = slot_report.get("slot")
        cases = slot_report.get("cases")
        if type(slot) is not int or slot in seen or not isinstance(cases, list):
            raise ValueError("Invalid or duplicate reference slot")
        if len(cases) != len(ADOPTIONS) * len(CAPS):
            raise ValueError(f"Reference slot {slot} has unexpected case count")
        seen.add(slot)
        evidence = load_json(input_dir / f"{slot}.json")
        if evidence.get("slot") != slot or not isinstance(evidence.get("fees"), list):
            raise ValueError(f"Evidence slot mismatch for {slot}")
        rows = [validate_row(row) for row in evidence["fees"]]
        if len(rows) != slot_report.get("baseline", {}).get("packed"):
            raise ValueError(f"Evidence row count mismatch for {slot}")
        checked_rows += len(rows)
        for ordering in values:
            ordered = reorder(rows, ordering)
            for index, adoption in enumerate(ADOPTIONS):
                result = [pack(ordered, cap, adoption) for cap in CAPS]
                if ordering == "observed":
                    for offset, actual in enumerate(result):
                        expected = cases[index * len(CAPS) + offset]
                        if (
                            actual["packed"] != expected.get("packed")
                            or actual["leaderLamports"]
                            != expected.get("leaderLamports")
                        ):
                            raise ValueError(
                                f"Observed-order reconciliation failed for slot {slot}"
                            )
                        checked_pairs += 1
                delta = values[ordering][str(adoption)]
                delta["packedDelta"] += result[1]["packed"] - result[0]["packed"]
                delta["leaderLamportsDelta"] += (
                    result[1]["leaderLamports"] - result[0]["leaderLamports"]
                )
    if reference.get("rows") != checked_rows:
        raise ValueError("Reference row count differs from evidence")
    return {
        "schemaVersion": 1,
        "scope": "Offline order sensitivity for the frozen constrained fee study.",
        "model": {
            "byteLimit": BYTE_LIMIT,
            "cuLimit": CU_LIMIT,
            "entryBytes": ENTRY_BYTES,
            "leaderBaseFeePerSignature": LEADER_BASE_FEE_PER_SIGNATURE,
        },
        "reference": {
            "observedBlocks": reference.get("observedBlocks"),
            "selectedBlocks": len(slots),
            "rows": checked_rows,
            "firstSlot": reference.get("firstSlot"),
            "lastSlot": reference.get("lastSlot"),
            "manifestSha256": reference.get("manifestSha256"),
        },
        "reconciliation": {
            "observedOrderPairs": checked_pairs,
            "expectedPairs": len(slots) * len(ADOPTIONS) * len(CAPS),
        },
        "orderings": {
            "observed": "Original block order from the frozen RPC evidence.",
            "leader-proxy-descending": "Stable descending order by modeled leader fee proxy. Equal proxies retain observed order.",
            "reverse": "Reverse of observed block order.",
        },
        "results": values,
        "limitations": [
            "Every ordering is synthetic except observed order.",
            "This model omits account locks, account-data costs, verification costs, votes, tips, scheduler behavior and leader policy.",
            "The leader value is a fee proxy and not observed leader revenue.",
        ],
    }


def write_output(path: Path, result: dict[str, Any]) -> None:
    """Write once so a command cannot replace a prior generated result."""
    with path.open("x", encoding="utf-8") as destination:
        json.dump(result, destination, indent=2, sort_keys=True)
        destination.write("\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = study(load_json(args.reference), args.input_dir)
    write_output(args.output, result)


if __name__ == "__main__":
    main()
