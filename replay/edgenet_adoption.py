#!/usr/bin/env python3
"""Model TxV2 ML-DSA-44 wire sizes from the saved mainnet block sample.

This command is offline.  It selects a nested, deterministic share of the
saved non-vote rows and replaces every existing signer slot in those selected
transactions with an ML-DSA-44 slot.  It reports wire-limit counts only.  It
does not submit transactions to Edgenet, execute a validator, model shreds,
or predict disk I/O.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ROWS = ROOT / "replay" / "blocks.csv.gz"
ADOPTIONS = (0, 10, 25, 50, 100)
LIMITS = (8192, 12288)
ML_DSA_44_SLOT_BYTES = 3734


def bucket(identity: str) -> int:
    """Return a stable 0..99 bucket for nested adoption cohorts."""
    digest = hashlib.sha256(identity.encode("ascii")).digest()
    return int.from_bytes(digest[:8], "big") % 100


def row_identity(row: dict[str, int]) -> str:
    """Use the saved block position, which is present for every sample row."""
    return f"{row['block']}:{row['index']}"


def parse_row(row: dict[str, str]) -> dict[str, int]:
    required = ("block", "index", "bytes", "signers", "message_bytes")
    try:
        value = {key: int(row[key]) for key in required}
    except (KeyError, TypeError, ValueError):
        raise ValueError("invalid saved block row") from None
    if value["block"] < 0 or value["index"] < 0:
        raise ValueError("invalid saved block position")
    if value["bytes"] <= 0 or value["signers"] <= 0 or value["message_bytes"] <= 0:
        raise ValueError("invalid non-positive saved block row")
    value["bucket"] = bucket(row_identity(value))
    value["pqBytes"] = value["message_bytes"] + value["signers"] * ML_DSA_44_SLOT_BYTES
    return value


def read_rows(path: Path | io.BytesIO) -> list[dict[str, int]]:
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source, strict=True)
            fields = reader.fieldnames or []
            if len(set(fields)) != len(fields):
                raise ValueError("duplicate saved column")
            return [parse_row(row) for row in reader]
    except (OSError, EOFError, csv.Error) as error:
        raise ValueError("unable to read saved block rows") from error


def _limits(values: Iterable[int]) -> dict[str, int]:
    sizes = list(values)
    return {str(limit): sum(size > limit for size in sizes) for limit in LIMITS}


def summarize(rows: Iterable[dict[str, int]]) -> dict[str, Any]:
    rows = list(rows)
    if not rows:
        raise ValueError("no saved block rows")
    if len({(row["block"], row["index"]) for row in rows}) != len(rows):
        raise ValueError("duplicate saved block position")
    scenarios = []
    for adoption in ADOPTIONS:
        adopted = [row for row in rows if row["bucket"] < adoption]
        wires = [row["pqBytes"] if row["bucket"] < adoption else row["bytes"] for row in rows]
        by_signers: dict[int, list[int]] = defaultdict(list)
        for row in adopted:
            by_signers[row["signers"]].append(row["pqBytes"])
        scenarios.append(
            {
                "adoption": adoption,
                "selectedTransactions": len(adopted),
                "selectedWireBytes": sum(row["pqBytes"] for row in adopted),
                "mixedWireBytes": sum(wires),
                "over": _limits(wires),
                "selectedBySignerCount": [
                    {
                        "signers": count,
                        "transactions": len(sizes),
                        "over": _limits(sizes),
                    }
                    for count, sizes in sorted(by_signers.items())
                ],
            }
        )
    return {
        "schemaVersion": 1,
        "kind": "offline-modeled-pq-wire-adoption",
        "source": "operator-supplied rows",
        "model": {
            "selectedSignerPolicy": "every existing signer uses ML-DSA-44",
            "mlDsa44SignerSlotBytes": ML_DSA_44_SLOT_BYTES,
            "selection": (
                "SHA-256 of ASCII decimal block:index, first 8 bytes as an unsigned "
                "big-endian integer modulo 100, selected below the adoption percentage"
            ),
            "nested": True,
            "limits": list(LIMITS),
        },
        "notMeasured": [
            "Edgenet acceptance or execution",
            "signature verification cost",
            "shreds, FEC sets, or network bytes",
            "validator disk I/O or SSD wear",
        ],
        "transactions": len(rows),
        "scenarios": scenarios,
    }


def write_output(path: Path, value: dict[str, Any]) -> None:
    with path.open("x", encoding="utf-8") as file:
        file.write(json.dumps(value, indent=2) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=Path, default=DEFAULT_ROWS)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    # Hash the same bytes we parse, even if a refresh replaces either file.
    compressed = args.rows.read_bytes()
    result = summarize(read_rows(io.BytesIO(compressed)))
    result["inputSha256"] = hashlib.sha256(compressed).hexdigest()
    if args.rows.resolve() == DEFAULT_ROWS:
        reference = DEFAULT_ROWS.with_name("blocks.json").read_bytes()
        study = json.loads(reference)
        result["source"] = "saved mainnet non-vote block sample"
        result["sourceCollectedAt"] = study["collected_at"]
        result["referenceSha256"] = hashlib.sha256(reference).hexdigest()
        group = study["groups"]["All non-vote transactions"]
        over = group["schemes"]["ml_dsa_44"]["all"]["over"]
        expected = {str(cap): over[str(cap)]["count"] for cap in LIMITS}
        if (
            study["slot_bytes"]["ml_dsa_44"] != ML_DSA_44_SLOT_BYTES
            or group["transactions"] != result["transactions"]
            or result["scenarios"][-1]["over"] != expected
        ):
            raise ValueError("saved study and adoption model disagree")
    if args.out:
        write_output(args.out, result)
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
