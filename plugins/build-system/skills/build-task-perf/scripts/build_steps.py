#!/usr/bin/env python3
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""Show where Firefox build tasks spend their time.

Reads public/profile_run-task-resource-usage.json, given as a Taskcluster task
ID, a local file, or a platform of the gecko.v2 index such as linux64-opt.
"""

import argparse
import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor

API = "https://firefox-ci-tc.services.mozilla.com/api"
ARTIFACT = "public/profile_run-task-resource-usage.json"
# Stricter than 22 characters, which macosx64-aarch64-debug has too.
TASK_ID = re.compile(
    r"^[A-Za-z0-9_-]{8}[Q-T][A-Za-z0-9_-][CGKOSWaeimquy26-][A-Za-z0-9_-]{10}[AQgw]$"
)
SAMPLES = {"CPU Use", "Memory", "IO", "NetIO", "Sampling Interval"}
PHASES = [
    "vcs-checkout (gecko)",
    "configure",
    "compile",
    "package-generated-sources",
    "package-tests",
    "buildsymbols",
    "package",
    "upload",
    "check",
    "task",
]
POST_BUILD = PHASES[3:7]


def get(url):
    request = urllib.request.Request(url, headers={"User-Agent": "build-steps"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def load(source, branch):
    """Return (label, creation date, CPU count, markers) of a build task, with
    markers as (name, start, end, data) tuples in seconds."""
    created = "?"
    if os.path.exists(source):
        with open(source, encoding="utf-8") as fh:
            profile = json.load(fh)
    else:
        task = source
        if not TASK_ID.match(source):
            index = f"gecko.v2.{branch}.latest.firefox.{source}"
            task = get(f"{API}/index/v1/task/{index}")["taskId"]
        created = get(f"{API}/queue/v1/task/{task}")["created"][:10]
        profile = get(f"{API}/queue/v1/task/{task}/artifacts/{ARTIFACT}")
    thread = profile["threads"][0]
    strings = thread["stringArray"]
    table = thread["markers"]
    markers = [
        (strings[name], start / 1000, end / 1000, data or {})
        for name, start, end, data in zip(
            table["name"], table["startTime"], table["endTime"], table["data"]
        )
        if end is not None
    ]
    meta = profile["meta"]
    label = meta.get("product", source)
    return label, created, meta.get("logicalCPUs", "?"), markers


def phases_of(markers):
    return {m[3]["phase"]: m for m in markers if m[0] == "Phase"}


def cpu_between(markers, start, end):
    """Return the average CPU use and iowait percentages over a time range."""
    totals = [0.0, 0.0]
    count = 0
    for name, s, e, data in markers:
        if name == "CPU Use" and s >= start and e <= end:
            totals[0] += float(data.get("cpuPercent", "0").rstrip("%"))
            totals[1] += float(data.get("iowait_pct", "0").rstrip("%"))
            count += 1
    return [t / count for t in totals] if count else None


def print_timeline(label, markers, min_duration):
    phases = phases_of(markers)
    starts = [phases[p][1] for p in POST_BUILD if p in phases]
    if not starts:
        print(f"\n## {label}: no packaging phase")
        return
    origin = phases["compile"][2] if "compile" in phases else min(starts)
    end = max(phases[p][2] for p in [*POST_BUILD, "upload", "check"] if p in phases)
    print(f"\n## {label}: steps after the build (seconds from its end)\n")
    print("| start | end | duration | CPU | iowait | step |")
    print("|--:|--:|--:|--:|--:|---|")
    for name, s, e, data in sorted(markers, key=lambda m: m[1]):
        if name in SAMPLES or s < origin - 0.1 or s > end or e - s < min_duration:
            continue
        cpu = cpu_between(markers, s, e)
        usage = f"{cpu[0]:.0f}% | {cpu[1]:.0f}%" if cpu else " | "
        detail = data.get("phase") or data.get("text") or data.get("file") or ""
        print(
            f"| {s - origin:.1f} | {e - origin:.1f} | {e - s:.1f} | {usage}"
            f" | {name} {str(detail)[:80]} |"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="+", metavar="TASK_ID|FILE|PLATFORM")
    parser.add_argument("--branch", default="autoland", help="default: autoland")
    parser.add_argument(
        "--min-duration", type=float, default=1.5, help="hide shorter steps (seconds)"
    )
    parser.add_argument(
        "--summary", action="store_true", help="only print the table of phases"
    )
    args = parser.parse_args()

    def try_load(source):
        try:
            return load(source, args.branch)
        except (OSError, KeyError, ValueError) as e:
            return f"{source}: {type(e).__name__}: {e}"

    with ThreadPoolExecutor(8) as executor:
        results = list(executor.map(try_load, args.sources))
    tasks = [r for r in results if not isinstance(r, str)]

    print("| task | created | CPUs | " + " | ".join(PHASES) + " |")
    print("|---|---|--:|" + "--:|" * len(PHASES))
    for label, created, cpus, markers in tasks:
        phases = phases_of(markers)
        cells = [
            f"{phases[p][2] - phases[p][1]:.1f}" if p in phases else ""
            for p in PHASES
        ]
        print(f"| {label} | {created} | {cpus} | " + " | ".join(cells) + " |")
    if not args.summary:
        for label, _, _, markers in tasks:
            print_timeline(label, markers, args.min_duration)
    errors = [r for r in results if isinstance(r, str)]
    for error in errors:
        print(f"\nerror: {error}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
