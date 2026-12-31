"""Publish aggregate projections of the three frozen replay reports."""
import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADOPTIONS = ("10", "25", "50", "100")


# Restrict publication to reviewed aggregate reports, including all nested fields.
PINS = {
    "peak_byte_pressure": "217d1b6e88fcefe960db5db022cc986a8de9345cb41315e75a6c03a007f07365",
    "token_cohorts": "b8ceab2b1345851965dfb4728c854a13c83cfbcabeaea2c1c94365fec5019cd3",
    "fee_order": "e1d20a4f98af34f547f3f7fe4c9d30f38639408a6613ddec2ff08f95155cdbda"
}


def project_peak(report):
    rows = sorted(report["rankedWindows"], key=lambda row: row["start"])
    if len(rows) != 226 or report["windowMinutes"] != 15:
        raise ValueError("expected 226 overlapping 15-minute windows")
    return {
        "start": rows[0]["start"],
        "end": rows[-1]["end"],
        "windowMinutes": 15,
        "minimumObservedBlocks": report["minimumObservedBlocks"],
        "percentile": report["percentile"],
        "blocks": [r["blocks"] for r in rows],
        "transactions": [r["transactions"] for r in rows],
        "minutesWithPressureAt100": [r["minutesWithPressure"] for r in rows],
        "times": [r["start"][11:16] for r in rows],
        "byAdoption": {
            adoption: {
                metric: [r["scenarios"][adoption][metric] for r in rows]
                for metric in ("packedDelta", "byteLimited12", "cuLimited12")
            }
            for adoption in ADOPTIONS
        },
        "limitations": report["limitations"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for study in ("token-cohorts", "peak-byte-pressure", "fee-order"):
        parser.add_argument("--" + study, type=Path, required=True)
    for name, path in vars(parser.parse_args()).items():
        report = json.loads(path.read_text())
        canonical = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
        if hashlib.sha256(canonical).hexdigest() != PINS[name]:
            raise ValueError(f"unreviewed {name} report")
        if report["schemaVersion"] != 1:
            raise ValueError("unknown report schema")
        if name == "peak_byte_pressure":
            data = project_peak(report)
        elif name == "token_cohorts":
            data = {k: report[k] for k in ("sample", "windows", "matchedDirectToken", "limitations")}
        else:
            data = {k: report[k] for k in ("model", "reference", "orderings", "reconciliation", "results", "limitations")}
        data.update(schemaVersion=1, cluster="mainnet-beta", commitment="finalized",
                    source="Helius LaserStream" if name == "peak_byte_pressure" else "Helius JSON-RPC")
        file = ROOT / "public" / (name.replace("_", "-") + ".json")
        file.write_text(json.dumps(data, separators=(",", ":")) + "\n")
    print("Run pnpm disclosures --write to apply provider metadata.")


if __name__ == "__main__":
    main()
