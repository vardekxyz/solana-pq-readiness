"""Audit rolling LaserStream minute coverage without reading transaction payloads."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def iso(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def window(db: sqlite3.Connection, end: int, minutes: int, pin: dict | None) -> dict:
    # Restrict by slot too. Later arrivals can share the export's last second.
    bounds = ""
    args = [end, end - minutes * 60, end]
    if pin is not None:
        bounds = " AND slot BETWEEN ? AND ?"
        args.extend([pin["firstSlot"], pin["lastSlot"]])
    rows = db.execute(
        "SELECT (? - time) / 60 AS offset_min, count(*), min(slot), max(slot), min(time), max(time) "
        "FROM slots WHERE time > ? AND time <= ?" + bounds + " GROUP BY offset_min ORDER BY offset_min",
        args,
    ).fetchall()
    if not rows:
        raise ValueError("no observations in window")
    offsets = [row[0] for row in rows]
    if any(type(i) is not int for i in offsets):
        raise ValueError("expected integer block times")
    gaps = [b - a - 1 for a, b in zip(offsets, offsets[1:]) if b > a + 1]
    result = {
        "blocks": sum(row[1] for row in rows),
        "firstSlot": min(row[2] for row in rows),
        "lastSlot": max(row[3] for row in rows),
        "firstTime": iso(min(row[4] for row in rows)),
        "lastTime": iso(max(row[5] for row in rows)),
        "expectedMinutes": minutes,
        "observedMinutes": len(rows),
        "missingMinutes": minutes - len(rows),
        "oldestMissingMinutes": minutes - offsets[-1] - 1,
        "newestMissingMinutes": offsets[0],
        "internalMissingMinutes": sum(gaps),
        "internalGapCount": len(gaps),
        "longestGapMinutes": max(gaps, default=0),
        "latestRunMinutes": next((i for i, offset in enumerate(offsets) if i != offset), len(rows)),
    }
    if pin is not None:
        for key in ("blocks", "firstSlot", "lastSlot", "firstTime", "lastTime", "observedMinutes"):
            if result[key] != pin[key]:
                raise ValueError(f"{minutes}-minute window does not match snapshot field {key}")
    return result


def report(journal: Path, snapshot: dict | None = None) -> dict:
    with closing(sqlite3.connect(journal.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if snapshot is None:
            end = db.execute("SELECT max(time) FROM slots").fetchone()[0]
            if type(end) is not int:
                raise ValueError("empty journal or invalid block times")
        else:
            try:
                stamp = datetime.strptime(snapshot["windowEnd"], "%Y-%m-%dT%H:%M:%S.000Z")
            except (TypeError, ValueError) as error:
                raise ValueError("expected snapshot windowEnd in UTC ending in .000Z") from error
            end = int(stamp.replace(tzinfo=timezone.utc).timestamp())
            if iso(end) != snapshot["windowEnd"]:
                raise ValueError("invalid snapshot windowEnd")
        windows = {}
        for name, minutes in (("day", 1440), ("week", 10080)):
            pin = snapshot["windows"][name] if snapshot is not None else None
            if snapshot is not None and not isinstance(pin, dict):
                raise ValueError(f"invalid {name} snapshot")
            windows[name] = window(db, end, minutes, pin)
    return {
        "windowEnd": iso(end),
        "scope": "Nonempty 60-second bins ending at windowEnd. This does not verify every block or live freshness.",
        "windows": windows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("--snapshot", type=Path, help="check the exported slot and time bounds")
    parser.add_argument("--require", choices=("day", "week"), help="exit 1 for any empty bins")
    args = parser.parse_args()
    try:
        snapshot = None
        if args.snapshot:
            snapshot = json.loads(args.snapshot.read_text(encoding="utf-8"))
            if not isinstance(snapshot, dict):
                raise ValueError("invalid snapshot")
        data = report(args.journal, snapshot)
    except (OSError, sqlite3.Error, KeyError, TypeError, ValueError, OverflowError) as error:
        print(f"Coverage check failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(data, indent=2))
    return int(bool(args.require and data["windows"][args.require]["missingMinutes"]))


if __name__ == "__main__":
    sys.exit(main())
