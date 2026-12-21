#!/usr/bin/env python3
"""Correlate observed IMU gaps with the live pipeline in CLOCK_BOOTTIME."""

import argparse
from bisect import bisect_left, bisect_right
import csv
from itertools import pairwise
import json
from pathlib import Path

GAP_NS = 10_000_000
WINDOW_NS = 100_000_000


def rows(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def write(path, data):
    if data:
        with path.open("x", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=data[0])
            writer.writeheader()
            writer.writerows(data)


def nearby(times, records, start, end):
    return records[bisect_left(times, start):bisect_right(times, end)]


def number(row, field):
    return int(row.get(field) or 0)


def audit(live, imu, out, watchdog=None, host_counters=None):
    report = json.loads((live / "report.json").read_text())
    start, end = report["host_observation_window_ns"]
    samples = [r for r in rows(imu) if start <= number(r, "ready_ns") <= end]
    cam = rows(live / "camera.csv") if (live / "camera.csv").exists() else []
    pipe = rows(live / "pipeline_frames.csv") if (live / "pipeline_frames.csv").exists() else []
    progress_path = live / "stabilized.encoder-progress.csv"
    encoder = rows(progress_path) if progress_path.exists() else []
    gc_paths = [path for path in (live / "timing_gc.csv", live / "timing_imu_gc.csv") if path.exists()]
    gc = sorted(({"origin": path.stem, **row} for path in gc_paths for row in rows(path)),
                key=lambda r: number(r, "start_ns"))
    camera_times = [number(r, "host_observation_ns") for r in cam]
    done_times = [number(r, "after_processing_ns") for r in pipe]
    encoder_times = [number(r, "observed_boottime_ns") for r in encoder]
    host_rows = [row for row in rows(watchdog) if row.get("boottime_ns")] if watchdog else []
    host_times = [number(row, "boottime_ns") for row in host_rows]
    counter_rows = rows(host_counters) if host_counters else []
    counter_times = [number(row, "boottime_ns") for row in counter_rows]

    out.mkdir(parents=True, exist_ok=False)
    events, raw_windows, camera_windows, pipe_windows, progress_windows, gc_windows, host_windows, counter_windows = (
        [], [], [], [], [], [], [], [],
    )
    for i, (prev, current) in enumerate(pairwise(samples)):
        left, right = number(prev, "ready_ns"), number(current, "ready_ns")
        if right-left <= GAP_NS:
            continue
        event = len(events)+1
        camera_range = nearby(camera_times, cam, left-WINDOW_NS, right+WINDOW_NS)
        pipe_range = nearby(done_times, pipe, left-WINDOW_NS, right+WINDOW_NS)
        progress = nearby(encoder_times, encoder, left-600_000_000, right+600_000_000)
        overlaps = [g for g in gc if number(g, "start_ns") <= right and number(g, "end_ns") >= left]
        prior = bisect_right(host_times, left)-1
        subsequent = bisect_left(host_times, right)
        host_range = host_rows[prior:subsequent+1] if prior >= 0 and subsequent < len(host_rows) else []
        counter_prior = bisect_right(counter_times, left)-1
        counter_after = bisect_left(counter_times, right)
        counter_range = (counter_rows[counter_prior:counter_after+1]
                         if counter_prior >= 0 and counter_after < len(counter_rows) else [])
        camera_in = nearby(camera_times, cam, left, right)
        done_in = nearby(done_times, pipe, left, right)
        peak_ns = lambda field: max((number(r, field) for r in pipe_range), default=0) or ""
        events.append({
            "event_id": event, "previous_id": prev["sample_id"], "next_id": current["sample_id"],
            "previous_ready_ns": left, "next_ready_ns": right, "gap_ns": right-left,
            "previous_burst_ns": number(prev, "read_complete_ns")-number(prev, "read_start_ns"),
            "after_previous_burst_ns": right-number(prev, "read_complete_ns"),
            "previous_thread_cpu_ns": prev.get("thread_cpu_ns", ""),
            "previous_scheduler_wait_ns": prev.get("scheduler_wait_ns", ""),
            "publish_to_first_poll_ns": (number(current, "first_poll_start_ns")-number(prev, "publish_complete_ns")
                                         if current.get("first_poll_start_ns") and prev.get("publish_complete_ns")
                                         else ""),
            "callbacks_in_gap": len(camera_in), "completed_frames_in_gap": len(done_in),
            "first_nearby_frame": pipe_range[0]["frame_id"] if pipe_range else "",
            "last_nearby_frame": pipe_range[-1]["frame_id"] if pipe_range else "",
            "nearby_peak_gpu_readback_ns": peak_ns("readback_ns"),
            "nearby_peak_encoder_submit_ns": peak_ns("submission_ns"),
            "nearby_peak_pipeline_csv_ns": peak_ns("previous_ledger_write_ns"),
            "nearby_peak_camera_copy_ns": max((number(r, "capture_copy_ns") for r in camera_range), default=0) or "",
            "encoder_progress_around_gap": len(progress),
            "gc_events_overlapping_gap": len(overlaps) if gc_paths else "",
            "watchdog_samples_bracketing_gap": len(host_range) if host_times else "",
            "host_counter_samples_bracketing_gap": len(counter_range) if counter_times else "",
            **{field: current.get(field, "") for field in (
                "poll_count", "poll_wall_ns", "max_poll_wall_ns", "wake_excess_ns",
                "previous_csv_wall_ns", "thread_cpu_ns", "scheduler_wait_ns", "publication_ns")},
        })
        for dest, subset in (
            (raw_windows, samples[max(0, i-3):i+5]), (camera_windows, camera_range),
            (pipe_windows, pipe_range), (progress_windows, progress), (gc_windows, overlaps), (host_windows, host_range),
            (counter_windows, counter_range),
        ):
            dest.extend({"event_id": event, **item} for item in subset)
    for name, entries in (
        ("gap-events", events), ("imu-windows", raw_windows), ("camera-windows", camera_windows),
        ("pipeline-windows", pipe_windows), ("encoder-progress-windows", progress_windows), ("gc-windows", gc_windows),
        ("watchdog-windows", host_windows), ("host-counter-windows", counter_windows),
    ):
        write(out / f"{name}.csv", entries)
    expected = report["imu"].get("gaps_over_limit", 0)
    if len(events) != expected:
        raise ValueError(f"Audit found {len(events)} gaps, report says {expected}")
    (out / "summary.json").write_text(json.dumps({
        "count": len(samples), "gaps_over_10ms": len(events), "clock": "CLOCK_BOOTTIME",
        "camera_pipeline_window_ns": WINDOW_NS,
        "historical_unavailable": [] if gc_paths else [
            "Per-poll calls and wake timings", "Thread schedstat", "GIL tracing", "GC events", "Per-write CSV timing",
        ],
    }, indent=2) + "\n")


if __name__ == "__main__":
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("live", type=Path)
    command.add_argument("output", type=Path)
    command.add_argument("--imu", type=Path)
    command.add_argument("--watchdog", type=Path)
    command.add_argument("--host-counters", type=Path)
    args = command.parse_args()
    audit(args.live, args.imu or args.live / "imu.csv", args.output, args.watchdog, args.host_counters)
