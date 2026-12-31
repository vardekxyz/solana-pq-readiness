"""Compare both packing caps on the same saved blocks at full PQ conversion."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "replay/laserstream/fixtures"
FIELDS = ("packed8", "packed12", "over8192", "over12288", "byteLimited8",
          "byteLimited12", "cuLimited8", "cuLimited12", "missingCu")


def classify(s: dict) -> tuple[str, int, int]:
    for key in FIELDS:
        if type(s.get(key)) is not int or s[key] < 0:
            raise ValueError(f"invalid packing count for {key}")
    if s["missingCu"]:
        raise ValueError("missingCu must be zero")
    gain = s["over8192"] - s["over12288"]
    delta = s["packed12"] - s["packed8"]
    # The packer charges simultaneous failures to compute first, so exclusions
    # are disjoint. Every additional eligible row must be packed or excluded.
    if gain < 0:
        raise ValueError("over8192 cannot be less than over12288")
    if delta != gain + s["byteLimited8"] - s["byteLimited12"] + s["cuLimited8"] - s["cuLimited12"]:
        raise ValueError("packed delta does not reconcile with eligibility and exclusions")
    if s["byteLimited8"]:
        bucket = "both" if s["byteLimited12"] else "only8"
    else:
        bucket = "only12" if s["byteLimited12"] else "neither"
    return bucket, delta, gain


def sample(db: sqlite3.Connection, fixture: dict) -> dict:
    groups = {name: dict(blocks=0, more=0, tied=0, fewer=0, eligibleGain=0, packedDelta=0,
                         byteLimited8=0, byteLimited12=0, cuLimited8=0, cuLimited12=0)
              for name in ("neither", "only8", "only12", "both")}
    for interval in fixture["intervals"]:
        bounds = [int(datetime.fromisoformat(interval[k]).timestamp()) for k in ("start", "end")]
        blocks = measured = observed_cu = 0
        counts = dict.fromkeys(interval["scenarios"]["100"], 0)
        minutes = set()
        pressure = set()
        for slot, stamp, raw in db.execute(
            "SELECT slot, time, result FROM slots WHERE time >= ? AND time < ?", bounds
        ):
            row = json.loads(raw)
            if row["slot"] != slot or row["time"] != stamp or row["missingCu"]:
                raise ValueError("inconsistent block or missing compute telemetry")
            scenarios = [s for s in row["scenarios"] if s["adoption"] == 100]
            if len(scenarios) != 1:
                raise ValueError("expected exactly one full conversion scenario")
            s = scenarios[0]
            bucket, delta, gain = classify(s)
            group = groups[bucket]
            group["blocks"] += 1
            group["more" if delta > 0 else "fewer" if delta < 0 else "tied"] += 1
            group["eligibleGain"] += gain
            group["packedDelta"] += delta
            for key in ("byteLimited8", "byteLimited12", "cuLimited8", "cuLimited12"):
                group[key] += s[key]

            blocks += 1
            minutes.add(stamp // 60)
            measured += row["measured"]
            observed_cu += row["observedCu"]
            if s["byteLimited12"]:
                pressure.add(stamp // 60)
            counts["byteLimited12"] += s["byteLimited12"]
            counts["cuLimited12"] += s["cuLimited12"]
            counts["packedDelta"] += delta
            counts["grossGain"] += max(delta, 0)
            counts["grossLoss"] += max(-delta, 0)
            counts["positiveBlocks"] += delta > 0
            counts["negativeBlocks"] += delta < 0
            counts["tiedBlocks"] += delta == 0
        if (len(minutes) != 15 or blocks != interval["blocks"] or measured != interval["transactions"]
                or observed_cu != interval["observedExecutionCu"] or len(pressure) != interval["minutesWithPressure"]
                or counts != interval["scenarios"]["100"]):
            raise ValueError(f"journal differs from frozen interval at {interval['start']}")
    return {"start": fixture["totals"]["start"], "end": fixture["totals"]["end"], "groups": groups}


def report(journal: Path) -> dict:
    with closing(sqlite3.connect(journal.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        samples = [sample(db, json.loads((FIXTURES / name).read_text()))
                   for name in ("packing-distribution.json", "packing-followup.json")]
    return {
        "schemaVersion": 1,
        "scope": "Full conversion. Groups indicate which wire caps saw modeled block byte exclusions. "
                 "Packed delta is 12 KiB minus 8 KiB. No inference about observed leader behavior.",
        "samples": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    print(json.dumps(report(parser.parse_args().journal), indent=2))
