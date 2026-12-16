"""Analyze sealed B04 timing evidence without changing source recordings."""

import argparse
from collections import Counter
from hashlib import file_digest
from pathlib import Path, PurePosixPath
import tarfile

from embedded_video_stabilizer import day3
from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.live_roll import phase_latency
from embedded_video_stabilizer.recording import read_json, rows, staged_directory, write_json, write_rows
from embedded_video_stabilizer.telemetry import percentiles_ns


def number(row: dict, key: str) -> int | None:
    value = row.get(key)
    return int(value) if value not in (None, "") else None


def file_digest_from_archive(path: Path, workset: Path) -> None:
    """Compare archive members to the transferred copies without extracting anything."""
    expected = {f"{workset.name}/{item.relative_to(workset).as_posix()}": day3.digest(item)
                for item in workset.rglob("*") if item.is_file()}
    seen = set()
    with tarfile.open(path, "r:*") as archive:
        for member in archive:
            name = PurePosixPath(member.name).as_posix()
            if member.isdir():
                continue
            if not member.isfile() or name not in expected or name in seen:
                raise ValueError(f"Unexpected archive member {name}")
            with archive.extractfile(member) as stream:
                if file_digest(stream, "sha256").hexdigest() != expected[name]:
                    raise ValueError(f"Archive content differs from the transferred file {name}")
            seen.add(name)
    if seen != set(expected):
        raise ValueError("The archive and transferred workset contain different files")


def interval_phase(left: int, right: int, window: list[int] | None) -> str:
    if window is None:
        return "no_active_window"
    if right < window[0]:
        return "before_active"
    if left > window[1]:
        return "after_active"
    if window[0] <= left <= right <= window[1]:
        return "active"
    return "crosses_active_boundary"


def post_read_remainder(left: dict, right: dict) -> int | None:
    components = [
        number(right, "poll_wall_ns"), number(right, "wait_wall_ns"), number(right, "previous_csv_wall_ns"),
        number(left, "publication_ns"),
    ]
    if any(value is None for value in components):
        return None
    # Writer batches run on a separate thread and are deliberately excluded.
    return (int(right["ready_ns"])-int(left["read_complete_ns"])-sum(components)
            -(number(left, "schedstat_read_wall_ns") or 0))


def gap_rows(imu: list[dict], camera: list[dict], decisions: list[dict], window: list[int] | None,
             offset_ns: int, bias: dict, gc_events: list[dict] | None) -> list[dict]:
    results = []
    gpu = [row for row in decisions if row["status"] == "stabilized"]
    for left, right in zip(imu, imu[1:]):
        a, b = int(left["ready_ns"]), int(right["ready_ns"])
        if b-a < IMU_GAP_NS:
            continue
        previous_done = int(left["read_complete_ns"])
        inside = [int(frame["frame_id"]) for frame in camera if a+offset_ns < int(frame["sensor_ns"]) < b+offset_ns]
        overlap = [int(row["frame_id"]) for row in gpu if previous_done < int(row["gpu_done_ns"])
                   and int(row["gpu_start_ns"]) < b]
        results.append({
            "left_sample_id": int(left["sample_id"]), "right_sample_id": int(right["sample_id"]),
            "left_ready_ns": a, "right_ready_ns": b, "observation_phase": interval_phase(a, b, window),
            "inside_bias_window": bool(bias and bias["first_sample_id"] <= int(left["sample_id"])
                                       and int(right["sample_id"]) <= bias["last_sample_id"]),
            "interval_ns": b-a, "previous_burst_ns": previous_done-int(left["read_start_ns"]),
            "previous_burst_done_to_right_ready_ns": b-previous_done,
            "camera_frames_strictly_inside_mapped_gap": " ".join(map(str, inside)),
            "gpu_calls_overlapping_post_read_span": " ".join(map(str, overlap)),
            "traced_gc_events_overlapping_post_read_span": sum(
                previous_done < int(row["end_ns"]) and int(row["start_ns"]) < b for row in gc_events
            ) if gc_events is not None else None,
            "poll_wall_ns": number(right, "poll_wall_ns"), "poll_max_ns": number(right, "max_poll_wall_ns"),
            "wait_requested_ns": number(right, "wait_requested_ns"), "wait_wall_ns": number(right, "wait_wall_ns"),
            "largest_wait_excess_ns": number(right, "wake_excess_ns"),
            "previous_csv_producer_ns": number(right, "previous_csv_wall_ns"),
            "previous_sensor_queue_publish_ns": number(left, "publication_ns"),
            "schedstat_delta_publication_to_publication_ns": number(right, "scheduler_wait_ns"),
            "thread_cpu_delta_publication_to_publication_ns": number(right, "thread_cpu_ns"),
            "unattributed_post_read_ns": post_read_remainder(left, right),
        })
    return results


def stats_between(path: Path, name: str, begin: str, end: str) -> dict:
    if not path.is_file():
        return {}
    return {name: percentiles_ns(int(row[end])-int(row[begin]) for row in rows(path))}


def audit_run(path: Path) -> tuple[dict, list[dict]]:
    manifest = path / "SHA256SUMS"
    if manifest.read_text(encoding="utf-8") != day3.evidence_manifest(path):
        raise ValueError(f"SHA-256 mismatch in {path}")
    ex = read_json(path / "experiment.json")
    metrics = read_json(path / "metrics.json")
    paths = [path / name for name in ("camera.csv", "imu.csv", "decisions.csv")]
    camera, imu, decisions = (list(rows(file)) if file.is_file() else [] for file in paths)
    accounting = metrics.get("accounting", {})
    camera_window = accounting.get("observation_window_ns")
    active = metrics.get("imu_observation_window_ns") or camera_window
    bias = metrics["fresh_bias"]
    gc_path = path / "gc.csv"
    gc_events = list(rows(gc_path)) if gc_path.is_file() else None
    gaps = gap_rows(imu, camera, decisions, active, ex["inputs"]["offset_ns"], bias, gc_events)
    counts = Counter(dict.fromkeys(("before_active", "active", "after_active", "crosses_active_boundary"), 0))
    counts.update(gap["observation_phase"] for gap in gaps)
    imu_metrics = metrics.get("imu") or {}
    if not imu_metrics and metrics["acceptance"] == "PASS":
        raise ValueError("A passing run needs an IMU observation window")
    if imu_metrics and counts["active"] != imu_metrics["intervals_at_or_over_10ms"]:
        raise ValueError(f"Active-window replay counts disagree in {path}")
    phases = phase_latency(decisions, camera_window[-1] if camera_window else None)
    dispatch_path = path / "imu-dispatch.csv"
    dispatch_active = None
    if active and dispatch_path.is_file():
        ready = {row["sample_id"]: int(row["ready_ns"]) for row in imu}
        delays = [int(row["consumer_dequeued_ns"])-int(row["read_complete_ns"]) for row in rows(dispatch_path)
                  if active[0] <= ready[row["sample_id"]] <= active[1]]
        dispatch_active = {
            "samples": len(delays), "timing": percentiles_ns(delays),
            "max_ms": max(delays)/1e6 if delays else None, "at_least_50_ms": sum(d >= 50_000_000 for d in delays),
        }
    return {
        "command": ex["command"], "source_revision": ex["git"]["revision"], "manifest_sha256": day3.digest(manifest),
        "fit_manifest_sha256": ex["inputs"]["fit_manifest_sha256"], "library_sha256": ex["inputs"]["library_sha256"],
        "acceptance": read_json(path / "outcome.json")["status"],
        "diagnostic": metrics.get("diagnostic"), "detailed_timing": metrics.get("imu_detailed_timing", False),
        "camera_observed": len(camera), "frame_outcomes": accounting.get("outcomes"),
        "imu_csv_observations": len(imu), "imu_csv_intervals_at_or_above_10ms": len(gaps),
        "counts_by_observation_phase": dict(counts),
        "roll_stream_intervals_at_or_above_10ms": (metrics.get("pose_stream") or {}).get("imu_intervals_at_or_above_10ms"),
        "roll_stream_imu_source_id_range": (metrics.get("pose_stream") or {}).get("imu_source_id_range"),
        "active_imu_window_ns": active, "camera_callback_window_ns": camera_window, "bias": bias,
        "lifecycle_boottime_ns": metrics.get("lifecycle_boottime_ns"),
        "timing_by_phase": phases, "processing_fps": metrics.get("steady_processing_fps"),
        "session_cpu_pct_one_core": metrics["mean_cpu_pct_one_core"],
        "active_imu_fps": imu_metrics.get("fps_or_hz"),
        "active_intervals": imu_metrics.get("intervals"), "active_max_interval_ms": imu_metrics.get("max_interval_ms"),
        "active_burst_timing": imu_metrics.get("read_time"),
        "sensor_csv_drops": imu_metrics.get("active_queue_drops"),
        "camera_copy_max_ns": accounting.get("max_camera_copy_ns"), "health": metrics["health"],
        "imu_backend": metrics.get("imu_backend", "python"), "gpu_dispatch": metrics.get("gpu_dispatch", "inline"),
        "camera_queue_peak": metrics.get("capture_queue_peak"), "imu_queue_peak": metrics.get("imu_queue_peak"),
        "gpu_work_queue": metrics.get("gpu_work_queue"), "native_imu_fifo": metrics.get("native_imu_fifo"),
        "frame_accounting_complete": accounting.get("complete_accounting"),
        "active_dispatch": dispatch_active,
        "trace_timing": {
            "gc_events_at_or_above_0_5_ms": len(gc_events) if gc_events is not None else None,
            "kernel_sched_schedstats": metrics.get("kernel_sched_schedstats"),
            **stats_between(path / "imu-dispatch.csv", "burst_done_to_consumer_dequeue", "read_complete_ns", "consumer_dequeued_ns"),
            **stats_between(path / "imu-writer.csv", "batch_enqueue_attempt_to_writer_start", "before_enqueue_ns", "writer_start_ns"),
            **stats_between(path / "imu-writer.csv", "batch_writerows_wall", "writer_start_ns", "writerows_done_ns"),
            "producer_csv": percentiles_ns(value for row in imu if (value := number(row, "previous_csv_wall_ns")) is not None),
            "sensor_queue_publish": percentiles_ns(value for row in imu if (value := number(row, "publication_ns")) is not None),
            "schedstat_read": percentiles_ns(value for row in imu if (value := number(row, "schedstat_read_wall_ns")) is not None),
        },
    }, gaps


def matched_overhead(runs: dict[str, dict]) -> dict:
    pairs = {}
    for mode in ("imu-only", "camera-imu", "camera-imu-gpu"):
        off = [name for name, run in runs.items() if run["diagnostic"] == mode and not run["detailed_timing"]]
        on = [name for name, run in runs.items() if run["diagnostic"] == mode and run["detailed_timing"]]
        if len(off) == len(on) == 1:
            baseline, traced = runs[off[0]], runs[on[0]]
            comparable = ("active_imu_fps", "active_max_interval_ms", "session_cpu_pct_one_core", "processing_fps")
            pairs[mode] = {
                "trace_off": off[0], "trace_on": on[0],
                "trace_on_minus_off": {key: traced[key]-baseline[key] for key in comparable
                                       if traced[key] is not None and baseline[key] is not None},
                "active_gaps_off_on": [run["counts_by_observation_phase"]["active"] for run in (baseline, traced)],
                "acceptance_off_on": [baseline["acceptance"], traced["acceptance"]],
                "matching_revisions_and_inputs": all(baseline[key] == traced[key] for key in (
                    "source_revision", "fit_manifest_sha256", "library_sha256",
                )),
            }
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", nargs="+", type=Path)
    parser.add_argument("--archive", type=Path, help="optional original tar archive for a single transferred workset")
    args = parser.parse_args()
    run_names = {path.name for path in args.runs}
    if len(run_names) != len(args.runs) or any(
        args.output.resolve().is_relative_to(path.resolve().parent) for path in args.runs
    ):
        parser.error("Use distinct run names and place results outside all input worksets")
    if args.archive is not None:
        parents = {path.parent for path in args.runs}
        if len(parents) != 1:
            parser.error("--archive requires a single transferred workset")
        file_digest_from_archive(args.archive, parents.pop())
    reports = {}
    with staged_directory(args.output) as stage:
        for path in args.runs:
            report, gaps = audit_run(path)
            reports[path.name] = report
            if gaps:
                write_rows(stage / f"{path.name}-gaps.csv", gaps[0], (gap.values() for gap in gaps))
        write_json(stage / "summary.json", {"runs": reports, "matched_trace_overhead": matched_overhead(reports)})
        (stage / "SHA256SUMS").write_text(day3.evidence_manifest(stage), encoding="utf-8")
    print(f"PASS verified and audited {len(reports)} sealed runs at {args.output}")


if __name__ == "__main__":
    main()
