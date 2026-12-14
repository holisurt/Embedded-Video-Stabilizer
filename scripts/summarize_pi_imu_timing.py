#!/usr/bin/env python3
"""Summarize detailed IMU timing with active-window and stage attribution."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

FIELDS = ("poll_count", "poll_wall_ns", "max_poll_wall_ns", "wake_excess_ns", "previous_csv_wall_ns",
          "thread_cpu_ns", "scheduler_wait_ns", "publication_ns")


def summary(directory: Path):
    report = json.loads((directory / "report.json").read_text())
    start, end = report["host_observation_window_ns"]
    timings = {field: [] for field in FIELDS}
    active_gaps = []
    last = None
    with (directory / "imu.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            stamp = int(row["ready_ns"])
            if not start <= stamp <= end:
                continue
            point = {field: int(row[field]) for field in FIELDS if row.get(field)}
            for field, value in point.items():
                timings[field].append(value)
            if last is not None and stamp-last >= 10_000_000:
                active_gaps.append({
                    "sample_id": int(row["sample_id"]), "ready_ns": stamp, "gap_ns": stamp-last, **point,
                })
            last = stamp

    def describe(values):
        if not values:
            return None
        p50, p95, p99 = np.percentile(values, (50, 95, 99))
        return {"p50": float(p50), "p95": float(p95), "p99": float(p99), "max": max(values)}

    output = report["output"] or {}
    h264 = output.get("h264") or {}
    result = {
        "workload": directory.name, "acceptance": report["acceptance"],
        "imu_timing_target": report.get("imu_timing_target"), "imu": report["imu"],
        "camera": report.get("camera"), "metrics": report["metrics"],
        "processed_fps": (output.get("steady_completion_intervals") or {}).get("fps_or_hz"),
        "decoded": h264.get("decoded_frames"), "timing": {k: describe(v) for k, v in timings.items()},
    }
    return result, active_gaps


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("input", type=Path)
    command.add_argument("output", type=Path)
    args = command.parse_args()
    kids = sorted(p for p in args.input.iterdir() if p.is_dir() and (p / "imu.csv").exists()) \
        if not (args.input / "imu.csv").exists() else [args.input]
    results, all_gaps = [], []
    for item in kids:
        if not (item / "report.json").exists():
            continue
        result, gaps = summary(item)
        results.append(result)
        all_gaps.extend({"workload": result["workload"], **gap} for gap in gaps)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "distributions.json").write_text(json.dumps(results, indent=2) + "\n")
    names = ("workload", "sample_id", "ready_ns", "gap_ns", *FIELDS)
    with (args.output / "timed-gap-events.csv").open("x", newline="") as stream:
        writer = csv.DictWriter(stream, names)
        writer.writeheader()
        writer.writerows(all_gaps)


if __name__ == "__main__":
    main()
