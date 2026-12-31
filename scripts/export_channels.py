#!/usr/bin/env python3
"""Derive a reviewable public SDK channel snapshot from a retest artifact."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import interop_retest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "data" / "sdk-channels.json")
    args = parser.parse_args()
    snapshot = snapshot_from_report(json.loads(args.report.read_text()))
    if args.output.exists():
        previous = json.loads(args.output.read_text())
        if datetime.fromisoformat(previous["observedAt"]) > datetime.fromisoformat(snapshot["observedAt"]):
            raise ValueError("refusing to replace newer channel metadata")
    args.output.write_text(json.dumps(snapshot, indent=2) + "\n")


def snapshot_from_report(report):
    """Select only allowlisted dist-tags already resolved by a full retest run."""
    if not isinstance(report, dict) or not isinstance(report.get("generated_at"), str):
        raise ValueError("invalid retest report")
    if datetime.fromisoformat(report["generated_at"]).tzinfo is None:
        raise ValueError("missing observation time zone")
    expected = {target["package"] for target in interop_retest.load_targets()}
    packages = {}
    for group in report.get("runs", []):
        package = group.get("package") if isinstance(group, dict) else None
        release = group.get("release", {}) if isinstance(group, dict) else {}
        channels = release.get("channels", []) if isinstance(release, dict) else []
        if package not in expected or package in packages or not isinstance(channels, list):
            raise ValueError("incomplete channel report")
        tags = {}
        for row in channels:
            if not isinstance(row, dict):
                raise ValueError("invalid channel report")
            tag, version = row.get("tag"), row.get("version")
            if tag not in {"latest", *sum(interop_retest.CHANNEL_TAGS.values(), ())}:
                raise ValueError("unapproved channel tag")
            if tag in tags or not isinstance(version, str) or not interop_retest.VERSION.fullmatch(version):
                raise ValueError("invalid channel report")
            tags[tag] = version
        if "latest" not in tags or "-" in tags["latest"]:
            raise ValueError("missing stable channel")
        packages[package] = tags
    if set(packages) != expected:
        raise ValueError("incomplete channel snapshot")
    return {"observedAt": report["generated_at"], "packages": packages}


if __name__ == "__main__":
    main()
