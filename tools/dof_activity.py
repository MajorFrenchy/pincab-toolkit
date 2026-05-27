#!/usr/bin/env python3
"\"\"\"Simple analyzer for DOF/DudesCab events in the VPX log.\"\""

from __future__ import annotations

import argparse
import datetime
import pathlib
import re
import sys
from typing import Iterable


EVENT_AUTO_START = "DudesCab auto-configuration starting"
EVENT_DETECT = "Detected and added DudesCab Controller"
EVENT_GREETING = "Dude's Cab says"
EVENT_OFF = "DudesCab OFF"


def parse_timestamp(line: str) -> datetime.datetime | None:
    match = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?)", line)
    if not match:
        return None
    try:
        return datetime.datetime.fromisoformat(match.group(1))
    except ValueError:
        try:
            return datetime.datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None


def scan_lines(lines: Iterable[str]):
    auto_cycles = []
    current = None

    for line in lines:
        text = line.rstrip("\n")
        if EVENT_AUTO_START in text:
            if current:
                auto_cycles.append(current)
            current = {
                "start_line": text,
                "start_ts": parse_timestamp(text),
                "detected": False,
                "greeting": None,
            }
            continue

        if not current:
            continue

        if EVENT_GREETING in text:
            current["greeting"] = text

        if EVENT_DETECT in text:
            current["detected"] = True

    if current:
        auto_cycles.append(current)
    return auto_cycles


def count_occurrences(lines: Iterable[str], needle: str) -> int:
    return sum(1 for line in lines if needle in line)


def describe_cycles(cycles: list[dict]):
    good = [c for c in cycles if c["detected"]]
    bad = [c for c in cycles if not c["detected"]]
    latest = cycles[-1]["start_ts"] if cycles else None
    print("DOF auto-configuration summary:")
    print(f"  {len(cycles)} attempts (latest start {latest or 'n/a'})")
    print(f"  {len(good)} succeeded, {len(bad)} never detected a controller")
    if bad:
        print("  Runs lacking detection (showing up to 5 most recent):")
        for run in bad[-5:]:
            ts = run["start_ts"] or "unknown"
            print(f"    * {ts}: {run['start_line'].strip()}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Inspect DOF/DudesCab activity in a VPX log")
    parser.add_argument(
        "--log",
        type=pathlib.Path,
        default=pathlib.Path.home()
        / "Library/Application Support/VPinballX/10.8/vpinball.log",
    )
    parser.add_argument("--recent", type=int, default=0, help="Show N latest DOF-relevant lines")
    return parser.parse_args()


def main(argv: Iterable[str] | None = None) -> int:
    args = parse_args() if argv is None else parse_args()
    if not args.log.exists():
        print(f"Log not found: {args.log}")
        return 1

    with args.log.open("r", encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()

    cycles = scan_lines(lines)
    describe_cycles(cycles)

    print()
    print("DOF output activity counts:")
    print(f"  {count_occurrences(lines, EVENT_OFF)} DudesCab OFF transitions")
    print(f"  {count_occurrences(lines, 'DOF core output')} DOF core output updates")
    print(f"  {count_occurrences(lines, EVENT_GREETING)} DudesCab greetings")

    if args.recent > 0:
        print()
        print(f"Showing last {args.recent} DOF/DudesCab entries:")
        needles = (EVENT_AUTO_START, EVENT_DETECT, EVENT_GREETING, "DOF core output")
        filtered = [line for line in lines if any(n in line for n in needles)]
        for line in filtered[-args.recent:]:
            print(line.rstrip())

    return 0


if __name__ == "__main__":
    sys.exit(main())
