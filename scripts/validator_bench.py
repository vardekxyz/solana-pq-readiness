#!/usr/bin/env python3
"""Run explicitly selected Infrastructure Lab measurements on a dedicated Linux host."""

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

if __package__:
    from . import (
        bench_agave,
        bench_cpu,
        bench_storage,
        validator_capture,
    )
    from . import validator_io as io
else:
    import bench_agave
    import bench_cpu
    import bench_storage
    import validator_capture
    import validator_io as io

PHASES = ("storage", "cpu", "replay", "observe")
BLOCK = Path("/sys/dev/block")


def backing(node):
    """Trace partitions and stacked root volumes to their physical parents."""
    node = node.resolve(strict=True)
    if (node / "partition").exists():
        return backing(node.parent)
    members = list((node / "slaves").iterdir())
    return (
        set().union(*(backing(child) for child in members)) if members else {node.name}
    )


def block(path):
    dev = path.stat().st_dev
    return (BLOCK / f"{os.major(dev)}:{os.minor(dev)}").resolve(strict=True)


def dedicated(path):
    # Require private directories on ordinary single-device filesystems.
    if not path.is_absolute() or path.resolve(strict=True) != path or not path.is_dir():
        raise ValueError("use an absolute, canonical directory")
    info = path.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077 or path.is_mount():
        raise ValueError("use an owned mode 0700 subdirectory below the mount")
    node = block(path)
    disk = node.parent if (node / "partition").exists() else node
    if not re.fullmatch(r"nvme[0-9]+n[0-9]+", disk.name) or disk.name in backing(
        block(Path("/"))
    ):
        raise ValueError("requires a separate local NVMe outside the OS volume")
    return disk.name


def devices(args):
    if not sys.platform.startswith("linux") or os.geteuid() == 0:
        raise ValueError("run on Linux as an unprivileged user")
    result = {}
    if args.scratch:
        result["shared"] = dedicated(args.scratch)
    if args.replay:
        result.update(ledger=dedicated(args.replay), accounts=dedicated(args.accounts))
    for value in args.device:
        role, name = io.parse_device(value)
        if role in result or not re.fullmatch("[a-zA-Z0-9_-]+", name):
            raise ValueError("invalid or duplicate device role")
        result[role] = name
    seen = set()
    for name in result.values():
        members = backing(Path("/sys/block") / name)
        if members & seen:
            raise ValueError("device roles must use separate physical disks")
        seen.update(members)
        io.read_stat(name)
    return result


def preflight(args):
    mapping = devices(args)
    if args.output and any(
        args.output.resolve().is_relative_to(path)
        for path in (args.scratch, args.replay, args.accounts)
        if path
    ):
        raise ValueError("store reports outside workload directories")
    if args.scratch:
        bench_storage.preflight(args.scratch, args.full)
    if args.cpu:
        bench_cpu.preflight()
    if args.replay:
        bench_agave.preflight(args.replay, args.accounts)
    if args.metrics:
        io.read_sidecar(
            str(args.metrics), datetime.now(UTC), min(2, args.observe * 0.02)
        )
    return mapping


def capture(mapping, job, args):
    """Bracket a synchronous job with real counter boundaries and a 1 Hz sampler."""
    names = list(mapping.values())
    samples = []
    errors = []
    stop = threading.Event()

    def sample():
        samples.append((time.monotonic(), [io.read_stat(n) for n in names]))

    def background():
        try:
            while not stop.wait(1):
                sample()
        except (OSError, ValueError) as exc:
            errors.append(exc)

    def counters(now):
        return (
            io.read_sidecar(str(args.metrics), now, min(2, args.observe * 0.02))
            if args.metrics
            else None
        )

    start = datetime.now(UTC)
    first = counters(start)
    sample()
    worker = threading.Thread(target=background, daemon=True)
    worker.start()
    try:
        result = job()
    finally:
        stop.set()
        worker.join()
    if errors:
        raise errors[0]
    sample()
    end = datetime.now(UTC)
    last = counters(end)
    metrics, histograms = io.metric_deltas(first, last)
    if set(histograms).difference(names):
        raise ValueError("unmapped metrics device")
    elapsed = samples[-1][0] - samples[0][0]
    report = io.aggregate(
        samples, list(mapping), elapsed, "linux", metrics, histograms, names, start, end
    )
    validator_capture.validate_report(report, "measured")
    if first and last:
        for label, point in (("start", first), ("end", last)):
            values = point["counters"]
            if {"clusterSlot", "replaySlot"} <= values.keys():
                result[label + "SlotLag"] = values["clusterSlot"] - values["replaySlot"]
    return result, report


def projection(report, args):
    hours = report["durationSeconds"] / 3600
    model = {}
    if args.hourly is not None:
        model["windowCost"] = hours * args.hourly
        model["hourlyRate"] = args.hourly
    if args.tbw:
        model["ratedTBW"] = args.tbw
        model["daysAtObservedRate"] = {
            d["role"]: args.tbw * 1e12 * hours / (24 * d["writeBytes"])
            if d["writeBytes"]
            else None
            for d in report["devices"]
        }
    return model


def save(path, data):
    payload = (
        json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()
    temp = path.with_suffix(".tmp")
    with temp.open("xb") as file:
        file.write(payload)
    temp.replace(path)
    return hashlib.sha256(payload).hexdigest()


def execute(args, mapping, summary):
    out = args.output
    out.mkdir(mode=0o700)
    phases = summary["phases"]
    save(out / "summary.json", summary)
    for phase in PHASES:
        if phases[phase]["status"] != "ready":
            continue
        print(f"Starting {phase}", file=sys.stderr, flush=True)
        phases[phase] = {"status": "running"}
        save(out / "summary.json", summary)
        try:
            report = None
            if phase == "storage":
                result, report = capture(
                    {"shared": mapping["shared"]},
                    lambda: bench_storage.run(args.scratch, args.full),
                    args,
                )
            elif phase == "cpu":
                result = bench_cpu.run()
            elif phase == "replay":
                result, report = capture(
                    {k: mapping[k] for k in ("ledger", "accounts")},
                    lambda: bench_agave.run(args.replay, args.accounts),
                    args,
                )
            else:

                def observe():
                    time.sleep(args.observe)
                    return {}

                result, report = capture(mapping, observe, args)
                if args.tbw or args.hourly is not None:
                    result["modeled"] = projection(report, args)
            entry = {"status": "completed", "result": result}
            if report:
                entry["ioSha256"] = save(out / f"{phase}-io.json", report)
            phases[phase] = entry
            save(out / "summary.json", summary)
        except (Exception, KeyboardInterrupt):
            phases[phase] = {"status": "failed"}
            save(out / "summary.json", summary)
            raise


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("plan", "check", "run", "rehearse"))
    p.add_argument(
        "--scratch", type=Path, help="private scratch directory on a separate NVMe"
    )
    p.add_argument("--full", action="store_true", help="extended fio profile")
    p.add_argument(
        "--cpu", action="store_true", help="build and time the pinned Agave benchmark"
    )
    p.add_argument("--replay", type=Path)
    p.add_argument("--accounts", type=Path)
    p.add_argument("--observe", type=int, metavar="SECONDS")
    p.add_argument("--device", action="append", default=[], metavar="ROLE=DEVICE")
    p.add_argument("--metrics", type=Path)
    p.add_argument("--hourly", type=float)
    p.add_argument("--tbw", type=float)
    p.add_argument("--output", type=Path, help="new private output directory")
    args = p.parse_args(argv)
    if bool(args.accounts) != bool(args.replay) or args.full and not args.scratch:
        p.error("pair --accounts with --replay and --full with --scratch")
    if args.tbw is not None and len(args.device) != 1:
        p.error("specify one device per endurance projection")
    if args.observe is not None:
        if (
            not 30 <= args.observe <= 86400
            or not args.device
            or args.cpu
            or args.scratch
            or args.replay
        ):
            p.error(
                "observe needs 30–86400 seconds and explicit devices, in a separate run"
            )
    elif args.device or args.metrics or args.hourly is not None or args.tbw is not None:
        p.error("devices, metrics and projections require --observe")
    if any(
        v is not None and (not math.isfinite(v) or not 0 < v <= 1e9)
        for v in (args.hourly, args.tbw)
    ):
        p.error("rates and ratings must be finite and positive, at most 1e9")
    if bool(args.output) != (args.action in ("run", "rehearse")):
        p.error("only run and rehearse require --output")
    selected = [k for k in PHASES if getattr(args, "scratch" if k == "storage" else k)]
    if (
        not selected
        and args.action in ("check", "run")
        or selected
        and args.action == "rehearse"
    ):
        p.error("select phases for check/run and omit them for rehearse")
    summary = {
        "schemaVersion": 1,
        "kind": "solpq-infrastructure-run",
        "action": args.action,
        "storageProfile": ("full" if args.full else "smoke") if args.scratch else None,
        "phases": {
            k: {"status": "ready" if k in selected else "not-requested"} for k in PHASES
        },
    }
    try:
        if args.action == "rehearse":
            report = io.fixture()
            validator_capture.validate_report(report, "synthetic")
            args.output.mkdir(mode=0o700)
            summary["fixtureSha256"] = save(args.output / "fixture-io.json", report)
            save(args.output / "summary.json", summary)
        elif args.action != "plan":
            mapping = preflight(args)
            if args.action == "run":
                execute(args, mapping, summary)
        else:
            for k in selected:
                summary["phases"][k]["status"] = "unchecked"
        print(json.dumps(summary, allow_nan=False))
        return 0
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"validator_bench: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
