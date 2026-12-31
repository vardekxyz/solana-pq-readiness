"""Match fixed Token-2022 peak slots to comparable LaserStream control slots.

The journal is opened read-only.  Matching intentionally uses only block-level
non-vote transaction counts, observed compute units, and slot distance; it never
uses program calls or any Token-2022 outcome.
"""

import argparse
import json
import math
import sqlite3
import statistics
from pathlib import Path

FIRST_SLOT = 486298511
LAST_SLOT = 486439999
SAMPLE_COMMIT = "22e6c9e"
EXPECTED_POPULATION = {
    "blocks": 122430,
    "totalMeasured": 52517411,
    "totalOver12288": 209170,
    "tokenMeasured": 2438106,
    "tokenOver12288": 137202,
}
EXPECTED_CONTROLS = (
    486388056,
    486382924,
    486357732,
    486374237,
    486333529,
    486363674,
    486377913,
    486337425,
    486417992,
    486355990,
)
PEAKS_PATH = Path(__file__).parents[1] / "data" / "token-peaks.json"


def _integer(row, key):
    value = row.get(key)
    if type(value) is not int or value < 0:
        raise ValueError(f"invalid {key}")
    return value


def normalize_row(row):
    """Keep the published totals and Token-2022 outcome separate from features."""
    token = row.get("programs", {}).get("Token-2022", {})
    normalized = {
        "slot": _integer(row, "slot"),
        "nonVotes": _integer(row, "nonVotes"),
        "observedCu": _integer(row, "observedCu"),
        "totalMeasured": _integer(row, "measured"),
        "totalOver12288": _integer(row, "over12288"),
        "tokenMeasured": _integer(token, "measured") if token else 0,
        "tokenOver12288": _integer(token, "over12288") if token else 0,
    }
    if not (
        normalized["tokenOver12288"] <= normalized["tokenMeasured"]
        <= normalized["totalMeasured"]
        and normalized["tokenOver12288"] <= normalized["totalOver12288"] <= normalized["totalMeasured"]
    ):
        raise ValueError("inconsistent Token-2022 counts")
    return normalized


def read_blocks(journal):
    """Read only the fixed, published sample range from an offline journal."""
    database = sqlite3.connect(Path(journal).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        blocks = {}
        for slot, raw in database.execute(
            "SELECT slot, result FROM slots WHERE slot BETWEEN ? AND ? ORDER BY slot",
            (FIRST_SLOT, LAST_SLOT),
        ):
            row = normalize_row(json.loads(raw))
            if row["slot"] != slot or slot in blocks:
                raise ValueError("journal slot mismatch")
            blocks[slot] = row
    finally:
        database.close()
    return blocks


def summarize(rows):
    keys = ("totalMeasured", "totalOver12288", "tokenMeasured", "tokenOver12288")
    return {
        "blocks": len(rows),
        "nonVotes": sum(row["nonVotes"] for row in rows),
        "observedCu": sum(row["observedCu"] for row in rows),
        **{key: sum(row[key] for row in rows) for key in keys},
    }


def load_peaks(path=PEAKS_PATH):
    report = json.loads(Path(path).read_text())
    if report.get("sampleCommit") != SAMPLE_COMMIT:
        raise ValueError("peak rows do not match the published sample")
    peaks = report.get("slots")
    if not isinstance(peaks, list) or len(peaks) != 10:
        raise ValueError("expected exactly ten fixed peak rows")
    slots = [entry.get("slot") for entry in peaks]
    if len(set(slots)) != len(slots) or any(not isinstance(slot, int) for slot in slots):
        raise ValueError("peak slots must be unique integers")
    return peaks


def assert_peak_alignment(blocks, peaks):
    for peak in peaks:
        slot = peak["slot"]
        row = blocks.get(slot)
        if row is None:
            raise ValueError("peak slot is absent from the journal")
        if row["tokenMeasured"] != peak.get("measured") or row["tokenOver12288"] != peak.get("oversized"):
            raise ValueError("peak rows do not align with the journal")


def match_controls(blocks, peak_slots):
    """Greedily select distinct controls using outcome-free block-level features."""
    if len(blocks) < len(peak_slots) * 2:
        raise ValueError("not enough slots for one-to-one controls")
    features = {
        slot: (math.log1p(row["nonVotes"]), math.log1p(row["observedCu"]))
        for slot, row in blocks.items()
    }
    deviations = tuple(statistics.pstdev(values[index] for values in features.values()) for index in range(2))
    if any(value == 0 for value in deviations):
        raise ValueError("matching features need non-zero variation")
    used = set(peak_slots)
    matches = []
    span = LAST_SLOT - FIRST_SLOT
    for peak in peak_slots:
        if peak not in features:
            raise ValueError("peak slot is absent from the journal")

        def cost(candidate):
            standardized = sum(
                ((features[peak][index] - features[candidate][index]) / deviations[index]) ** 2
                for index in range(2)
            )
            return standardized + ((peak - candidate) / span) ** 2

        # The slot is an explicit ascending tie-break, not journal insertion order.
        control = min((slot for slot in features if slot not in used), key=lambda slot: (cost(slot), slot))
        used.add(control)
        matches.append((peak, control, round(math.sqrt(cost(control)), 5)))
    return matches


def public_row(row):
    return {
        "slot": row["slot"],
        "nonVotes": row["nonVotes"],
        "observedCu": row["observedCu"],
        "total": {"measured": row["totalMeasured"], "over12288": row["totalOver12288"]},
        "token2022": {"measured": row["tokenMeasured"], "over12288": row["tokenOver12288"]},
    }


def public_totals(rows):
    totals = summarize(rows)
    return {
        "blocks": totals["blocks"],
        "nonVotes": totals["nonVotes"],
        "observedCu": totals["observedCu"],
        "total": {"measured": totals["totalMeasured"], "over12288": totals["totalOver12288"]},
        "token2022": {"measured": totals["tokenMeasured"], "over12288": totals["tokenOver12288"]},
    }


def build_report(blocks, peaks):
    population = summarize(list(blocks.values()))
    if {key: population[key] for key in EXPECTED_POPULATION} != EXPECTED_POPULATION:
        raise ValueError("journal does not match the published sample at 22e6c9e")
    ranked = sorted(blocks, key=lambda slot: (-blocks[slot]["tokenOver12288"], slot))
    if [row["slot"] for row in peaks] != ranked[:len(EXPECTED_CONTROLS)]:
        raise ValueError("peak selection does not match ranked journal slots")
    assert_peak_alignment(blocks, peaks)
    matches = match_controls(blocks, [peak["slot"] for peak in peaks])
    if tuple(control for _, control, _ in matches) != EXPECTED_CONTROLS:
        raise ValueError("control matching does not reproduce the published baseline")
    peak_rows = [blocks[peak] for peak, _, _ in matches]
    control_rows = [blocks[control] for _, control, _ in matches]
    return {
        "schemaVersion": 1,
        "sampleCommit": SAMPLE_COMMIT,
        "range": {"firstSlot": FIRST_SLOT, "lastSlot": LAST_SLOT},
        "population": public_totals(list(blocks.values())),
        "pairs": [
            {"peak": public_row(blocks[peak]), "control": public_row(blocks[control]), "distance": distance}
            for peak, control, distance in matches
        ],
        "aggregate": {"peaks": public_totals(peak_rows), "controls": public_totals(control_rows)},
        "methodology": (
            "Fixed peak rows are matched greedily without replacement to remaining slots by Euclidean distance "
            "over standardized log1p(nonVotes), standardized log1p(observedCu), and normalized slot distance. "
            "Token-2022 program calls and all outcomes are excluded from control selection; ascending slot is the tie-break."
        ),
        "limitations": (
            "This observational match balances only block-level activity, compute, and time proximity. It cannot establish "
            "causality or balance instruction mix, signer count, fees, leader behavior, account state, or overlapping program attribution."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path, help="offline LaserStream SQLite journal")
    args = parser.parse_args()
    print(json.dumps(build_report(read_blocks(args.journal), load_peaks()), separators=(",", ":"), sort_keys=True))


if __name__ == "__main__":
    main()
