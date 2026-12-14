"""Live bypass and diagnostic transport while the camera and IMU are uncalibrated."""

from contextlib import ExitStack
import csv
import os
from pathlib import Path
from threading import Event
from time import sleep

from embedded_video_stabilizer.capture import CameraSource, CameraFrame, boottime_ns
from embedded_video_stabilizer.hybrid_runtime import FrameConsumer
from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.imu.live_capture import ProcessImu, gc_trace, logged_imu, startup_bias
from embedded_video_stabilizer.recording import rows
from embedded_video_stabilizer.stab.warp import WarpRequest
from embedded_video_stabilizer.telemetry import WorkloadClock, intervals, percentiles_ns
from embedded_video_stabilizer.ui import BYPASS_LABEL, DIAGNOSTIC_LABEL


def summarize_imu_csv(path: Path, active_start: int, active_end: int) -> dict:
    """Keep numeric columns only, so a long capture does not retain raw CSV rows."""
    timestamps = []
    read_times = []
    drops = missing_ids = starts_after_gap = 0
    previous_id = None
    for row in rows(path):
        observed = int(row["ready_ns"])
        if active_start <= observed <= active_end:
            if timestamps and observed-timestamps[-1] >= IMU_GAP_NS:
                starts_after_gap += 1
            if row.get("sample_id"):
                sample_id = int(row["sample_id"])
                if previous_id is not None:
                    if sample_id <= previous_id:
                        raise ValueError("IMU IDs must increase")
                    missing_ids += sample_id-previous_id-1
                previous_id = sample_id
            timestamps.append(observed)
            read_times.append(int(row["read_complete_ns"])-int(row["read_start_ns"]))
            drops += row["status"] != "queued"
    timing = intervals(timestamps, gap_ns=IMU_GAP_NS)
    return {
        **timing,
        "read_time": percentiles_ns(read_times),
        "active_queue_drops": drops,
        "missing_logged_sample_ids": missing_ids,
        "intervals_at_or_over_10ms": starts_after_gap,
        "continuous_observation": len(timestamps) >= 2 and not (
            drops or missing_ids or starts_after_gap or timing["non_monotonic"]
        ),
    }


def run_live(
    target: Path, config: dict, *, library: Path | None, diagnostic: bool, duration_s: int,
    sensors: str, encoder: bool, preview: bool, direct_preview: bool, rotate_180: bool,
    overload_ms: float, stop: Event,
) -> dict:
    if duration_s <= 0 or sensors not in ("camera", "imu", "both"):
        raise ValueError("Live acquisition requires a positive duration and selected sensors")
    if sensors == "imu" and (diagnostic or encoder or preview or direct_preview or overload_ms):
        raise ValueError("IMU-only mode cannot use video sinks or diagnostic frames")
    if direct_preview and (diagnostic or preview):
        raise ValueError("Direct camera preview is a separate bypass component test")
    if overload_ms < 0:
        raise ValueError("Overload delay must be nonnegative")

    size = (config["camera"]["width"], config["camera"]["height"])
    fps = config["camera"]["target_fps"]
    capacity = config["runtime"]["frame_queue_capacity"]
    request = WarpRequest(size, [[1, 0, 23], [0, 1, 11], [0, 0, 1]]) if diagnostic else None
    label = DIAGNOSTIC_LABEL if diagnostic else BYPASS_LABEL
    clock = WorkloadClock()
    bias_info = None
    camera = None
    consumer = None
    imu = None
    active_start = boottime_ns()
    imu_backend = os.environ.get("EVS_IMU_WORKER", "thread")
    if imu_backend not in ("thread", "process"):
        raise ValueError("EVS_IMU_WORKER must be thread or process")
    imu_csv_mode = os.environ.get("EVS_IMU_CSV", "inline")
    if imu_csv_mode not in ("inline", "batch"):
        raise ValueError("EVS_IMU_CSV must be inline or batch")
    batch = imu_csv_mode == "batch"
    timing = os.environ.get("EVS_IMU_TIMING") == "1"

    def log_camera(frame: CameraFrame, status: str) -> None:
        camera_csv.writerow((frame.frame_id, frame.camera_sequence, frame.sensor_timestamp_ns,
                             frame.exposure_us, frame.host_observation_ns, frame.scaler_crop, status, frame.copy_ns))

    with ExitStack() as stack:
        stack.enter_context(gc_trace(target / "timing_gc.csv", timing))
        if sensors != "camera":
            settings = config["imu"]
            if imu_backend == "process":
                imu = stack.enter_context(ProcessImu(target, settings, timing, batch))
                bias_info = imu.bias
            else:
                imu = stack.enter_context(logged_imu(target, settings, timing, batch))
                bias_info = startup_bias(imu, stop, target.name)
        if sensors != "imu" and not stop.is_set():
            sensor_file = stack.enter_context((target / "camera.csv").open("x", newline="", encoding="utf-8"))
            camera_csv = csv.writer(sensor_file)
            camera_csv.writerow(("frame_id", "camera_sequence", "sensor_timestamp_ns", "exposure_us",
                                 "host_observation_ns", "scaler_crop", "status", "capture_copy_ns"))
            consumer = stack.enter_context(FrameConsumer(
                target, config, library=library, backend="egl_gles" if diagnostic else "bypass",
                hardware_encode=encoder, preview=preview,
            ))
            camera = stack.enter_context(CameraSource(
                size, fps=fps, capacity=capacity, rotate_180=rotate_180, observe=log_camera,
                limit_frames=duration_s*fps, direct_preview=direct_preview,
            ))
            active_start = boottime_ns()
            for frame in camera.frames():
                if stop.is_set():
                    camera.finished.set()
                if imu:
                    if imu_backend == "process":
                        imu.check()
                    else:
                        imu.drain_pending()
                        if imu.error is not None:
                            raise RuntimeError("Concurrent IMU capture failed") from imu.error
                if overload_ms:
                    sleep(overload_ms/1000)
                consumer.emit(frame.pixels, frame_id=frame.frame_id, sensor_ns=frame.sensor_timestamp_ns,
                              request=request, observed_ns=frame.host_observation_ns, label=label,
                              measure_mask=diagnostic, phase="drain" if camera.finished.is_set() else "steady")
        elif sensors == "imu":
            active_start = boottime_ns()
            deadline = active_start + duration_s*1_000_000_000
            while not stop.is_set() and boottime_ns() < deadline:
                if imu_backend == "process":
                    imu.check()
                    stop.wait(0.02)
                else:
                    imu.get()
        active_end = boottime_ns()
        if imu and imu_backend == "thread" and imu.error is not None:
            raise RuntimeError("IMU capture failed") from imu.error
    elapsed = clock.summary()
    cam_metrics = None
    imu_metrics = None
    if camera:
        logs = list(rows(target / "camera.csv"))
        cam_timestamps = [int(row["sensor_timestamp_ns"]) for row in logs]
        host_times = [int(row["host_observation_ns"]) for row in logs]
        sequence = [int(row["camera_sequence"]) for row in logs if row["camera_sequence"] != ""]
        gaps = sum(max(b-a-1, 0) for a, b in zip(sequence, sequence[1:]))
        seq_reversals = sum(b <= a for a, b in zip(sequence, sequence[1:]))
        cam_metrics = {
            **intervals(cam_timestamps, gap_ns=50_000_000),
            "configuration": camera.configuration, "sequence_observations": len(sequence),
            "sequence_gaps": gaps, "sequence_non_monotonic": seq_reversals,
            "observed_queue_high_water": camera.peak, "queue_drops": camera.dropped,
            "sensor_to_observation": percentiles_ns(h-s for h, s in zip(host_times, cam_timestamps)),
            "capture_copy": percentiles_ns(int(row["capture_copy_ns"]) for row in logs),
            "negative_host_sensor_differences": sum(h < s for h, s in zip(host_times, cam_timestamps)),
            "first_host_observation_ns": host_times[0] if host_times else None,
            "last_host_observation_ns": host_times[-1] if host_times else None,
            "first_scaler_crop": logs[0]["scaler_crop"] if logs else None,
            "last_scaler_crop": logs[-1]["scaler_crop"] if logs else None,
        }
        if host_times:
            active_start, active_end = host_times[0], host_times[-1]
    if imu:
        imu_metrics = {
            **summarize_imu_csv(target / "imu.csv", active_start, active_end),
            "worker": imu_backend, "detailed_timing": timing, "csv_mode": imu_csv_mode,
            "observed_queue_high_water": imu.peak, "queue_drops_total_including_warmup": imu.dropped,
            "bias_estimate": bias_info, "acquisition_clock": "CLOCK_BOOTTIME",
            "estimated_sample_event": "host observation of data-ready; physical sample time unobserved",
            "register_counts_columns": "ax,ay,az,temp,gx,gy,gz (signed big-endian 16 bit)",
        }
    output = consumer.summary() if consumer else None
    thermal = elapsed["pi_end"]["throttled"]
    accounted = not camera or camera.captured == camera.dropped + consumer.processed
    camera_rate = cam_metrics["fps_or_hz"] if cam_metrics else None
    imu_rate = imu_metrics["fps_or_hz"] if imu_metrics else None
    if stop.is_set():
        status = "SKIPPED"
    elif overload_ms:
        status = "PASS" if accounted and camera.dropped > 0 else "FAIL"
    else:
        passed_camera = not camera or (
            accounted and camera.dropped == 0 and cam_metrics["sequence_gaps"] == 0
            and cam_metrics["sequence_non_monotonic"] == 0 and cam_metrics["gaps_over_limit"] == 0
            and cam_metrics["negative_host_sensor_differences"] == 0
            and camera_rate is not None and camera_rate >= 29.7
            and output["steady_completion_intervals"]["fps_or_hz"] is not None
            and output["steady_completion_intervals"]["fps_or_hz"] >= 29.7
        )
        passed_imu = not imu or (
            imu_rate is not None and imu_metrics["active_queue_drops"] == 0 and imu_metrics["non_monotonic"] == 0
            and imu_metrics["missing_logged_sample_ids"] == 0 and 190 <= imu_rate <= 210
        )
        passed_preview = not preview or (output["preview"]["submitted"] > 0 and not output["preview"]["failed"])
        status = "PASS" if passed_camera and passed_imu and passed_preview and thermal == "throttled=0x0" else "FAIL"
    return {
        "mode": "LIVE_DIAGNOSTIC_WARP" if diagnostic else "LIVE_BYPASS", "display_label": label,
        "acceptance": status, "frame_accounting_complete": accounted, "config": config,
        "metrics": elapsed, "camera": cam_metrics, "imu": imu_metrics, "output": output,
        "imu_timing_target": None if not imu else "PASS" if imu_metrics["continuous_observation"] else "FAIL",
        "requested_duration_s": duration_s, "intentional_overload_ms": overload_ms,
        "host_observation_window_ns": [active_start, active_end],
        "motion_calibration": "BLOCKED", "preview_confirmation": "UNVERIFIED" if preview or direct_preview else "SKIPPED",
    }
