"""Project 16 Day 2 hybrid replay, live diagnostics and benchmark entry point."""

import argparse
from collections import deque
import csv
from enum import StrEnum
from itertools import zip_longest
from pathlib import Path
import signal
from threading import Event
from time import perf_counter, perf_counter_ns, sleep

import cv2

from embedded_video_stabilizer.calibration import load_measured_calibration
from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.gpu.validation import encode_marker, validate_geometry
from embedded_video_stabilizer.hybrid_runtime import FrameConsumer
from embedded_video_stabilizer.live import run_live
from embedded_video_stabilizer.offline import DIAGNOSTIC_HEADER
from embedded_video_stabilizer.recording import (
    frame_pts_ns, load_replay, profile_git_state, read_json, write_json,
)
from embedded_video_stabilizer.replay_prefetch import ReplayDecoder
from embedded_video_stabilizer.stab.orientation import integrate_gyro
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother, SmoothedOrientation
from embedded_video_stabilizer.stab.warp import WarpRequest, rotation_warp
from embedded_video_stabilizer.telemetry import WorkloadClock


class Mode(StrEnum):
    SYNTHETIC_REPLAY = "SYNTHETIC_REPLAY"
    LIVE_BYPASS = "LIVE_BYPASS"
    LIVE_DIAGNOSTIC_WARP = "LIVE_DIAGNOSTIC_WARP"
    LIVE_CALIBRATED_STABILIZATION = "LIVE_CALIBRATED_STABILIZATION"


class BlockedMode(RuntimeError):
    """A mandatory operating prerequisite is absent."""


def guard_mode(mode: Mode, *, size: tuple[int, int], calibration: Path | None) -> None:
    if mode == Mode.LIVE_CALIBRATED_STABILIZATION:
        if calibration is None:
            raise BlockedMode("BLOCKED: measured calibration and verified rigid assembly are required")
        try:
            load_measured_calibration(calibration, width=size[0], height=size[1])
        except (ValueError, OSError) as error:
            raise BlockedMode(f"BLOCKED: acceptable measured calibration is required ({error})") from error
        raise BlockedMode("BLOCKED: measured calibration cannot establish a verified rigid assembly")
    if calibration is not None:
        raise ValueError("Replay uses dataset calibration; live diagnostics use no motion calibration")


def run_synthetic(
    dataset: Path, target: Path, profile: dict, *, library: Path, backend: str, encoded: bool,
    paced: bool, geometry_only: bool, allow_host_renderer: bool, stop: Event,
) -> dict:
    clock = WorkloadClock()
    replay = load_replay(dataset, profile)
    if replay.metadata["status"] != "synthetic":
        raise ValueError("The Day 2 replay mode is synthetic-only")
    fps = profile["camera"]["target_fps"]
    size = replay.calibration.image_size_px
    config = profile["stabilization"]
    capacity = profile["runtime"]["frame_queue_capacity"]
    poses = None
    smoother = None
    orientation_init_ns = 0
    if not geometry_only:
        started = perf_counter_ns()
        trajectory = integrate_gyro(replay.gyro, replay.alignment, R_ci=replay.calibration.R_ci,
                                    bias=replay.calibration.bias)
        poses = trajectory.at(replay.frame_timestamps_ns, clock=replay.alignment.camera,
                              max_gap_ns=replay.max_frame_gap_ns)
        smoother = OrientationSmoother(lookahead_frames=config["lookahead_frames"],
                                       strength=config["strength"], queue_capacity=capacity)
        orientation_init_ns = perf_counter_ns()-started
    cpu_only = backend == "cpu_reference"
    if encoded and (cpu_only or allow_host_renderer):
        raise ValueError("Hardware encode verification requires V3D-processed frames")
    diagnostic = WarpRequest(size, [[1, 0, 23], [0, 1, 11], [0, 0, 1]])
    pending = deque()
    peak_pending = 0
    consumer = FrameConsumer(target, profile, library=library, backend=backend, hardware_encode=encoded,
                             require_v3d=not allow_host_renderer)
    decoded_budget = capacity - (1 if geometry_only else config["lookahead_frames"] + 1) - 1
    decoder = ReplayDecoder(dataset / "raw.mp4", size, fps=fps, capacity=decoded_budget)
    with (target / "orientations.csv").open("x", newline="", encoding="utf-8") as ledger, consumer, decoder:
        writer = csv.writer(ledger)
        writer.writerow(DIAGNOSTIC_HEADER)

        def emit(pose: SmoothedOrientation, *, phase: str = "steady") -> None:
            fid, frame = pending.popleft()
            if fid != pose.frame_id:
                raise RuntimeError("Synthetic replay frame/pose lineage differs")
            timestamp = replay.frame_timestamps_ns[fid]
            start_request = perf_counter_ns()
            request = rotation_warp(replay.calibration, pose.measured, pose.smoothed, zoom=config["crop_zoom"])
            request_ns = perf_counter_ns()-start_request
            fraction = consumer.emit(frame.pixels, frame_id=fid, sensor_ns=timestamp, request=request,
                                     measure_mask=True, phase=phase, decode_ns=frame.decode_ns,
                                     input_conversion_ns=frame.convert_ns, pose_request_ns=request_ns)
            writer.writerow((fid, timestamp, frame_pts_ns(fid, fps), *pose.measured, *pose.smoothed, fraction))

        begin = perf_counter()
        for fid, (frame, timestamp) in enumerate(zip_longest(
            decoder, replay.frame_timestamps_ns,
        )):
            if stop.is_set():
                break
            if frame is None or timestamp is None:
                raise ValueError("Decoded frame count differs from synthetic sensor lineage")
            if paced:
                sleep(max(0, begin + fid/fps - perf_counter()))
            if geometry_only:
                consumer.emit(frame.pixels, frame_id=fid, sensor_ns=timestamp, request=diagnostic, measure_mask=True,
                              decode_ns=frame.decode_ns, input_conversion_ns=frame.convert_ns)
                peak_pending = 1
                continue
            if len(pending) >= capacity:
                raise RuntimeError("Synthetic lookahead queue overflow")
            pending.append((fid, frame))
            peak_pending = max(peak_pending, len(pending))
            result = smoother.push(poses.quaternions[fid])
            if result is not None:
                emit(result)
        if smoother:
            for result in smoother.drain():
                emit(result, phase="drain")
        if pending:
            raise RuntimeError("Synthetic orientation drain left unaccounted frames")
    duration = clock.summary()
    output = consumer.summary()
    frames = len(replay.frame_timestamps_ns)
    output_complete = consumer.processed == frames
    completion_rate = output["steady_completion_intervals"]["fps_or_hz"]
    thermal = duration["pi_end"]["throttled"]
    pass_rate = not paced or (completion_rate is not None and completion_rate >= 29.7)
    status = "SKIPPED" if stop.is_set() else (
        "PASS" if output_complete and pass_rate and (thermal == "throttled=0x0" or allow_host_renderer) else "FAIL"
    )
    record = {
        "mode": "SYNTHETIC_REPLAY", "status": "synthetic", "acceptance": status, "config": profile,
        "session_id": replay.metadata["session_id"], "workload": "diagnostic" if geometry_only else "stabilization",
        "input_frames": frames, "emitted_frames": consumer.processed, "dropped_frames": 0,
        "rejected_frames": 0, "unread_after_stop": frames-consumer.processed, "peak_pending_frames": peak_pending,
        "replay_prefetch_capacity": decoder.capacity, "replay_prefetch_observed_peak": decoder.peak,
        "paced": paced, "initialization_s": begin-(clock.started_ns/1e9),
        "lookahead_frames": 0 if geometry_only else config["lookahead_frames"],
        "lookahead_ms": 0 if geometry_only else config["lookahead_frames"]*1000/fps,
        "orientation_init_ns": orientation_init_ns,
        "processing_wall_s": duration["wall_s"], "processing_frames_per_s": consumer.processed/duration["wall_s"],
        "metrics": duration, "output": output, "backend": backend, "revision": profile_git_state(),
        "encoding": "h264_v4l2m2m bcm2835-codec" if encoded else "none",
    }
    write_json(target / "processing.json", record)
    return record


def validate_embedded_replay(dataset: Path, target: Path) -> dict:
    from embedded_video_stabilizer.evaluation import evaluate_synthetic

    processing = read_json(target / "processing.json")
    output = processing.get("output", {})
    if not output.get("h264") or "V3D" not in (output.get("renderer") or ""):
        raise ValueError("Embedded replay acceptance requires V3D and verified hardware H.264")
    metrics = evaluate_synthetic(dataset, target, check=False)
    expected = processing["input_frames"]
    gates = {
        "paired_frames": metrics["decoded_frames"] == {"raw": expected, "stabilized": expected},
        "orientation_error": metrics["orientation_error_deg"]["max"] <= 0.03,
        "invalid_area": metrics["border"]["max_invalid_fraction"] <= 0.001,
        "replay_transport": processing["acceptance"] == "PASS",
    }
    if metrics["scenario"] == "stationary":
        gates["stationary_jitter"] = max(metrics["jitter_deg_s"].values()) <= 1e-6
    else:
        gates["jitter_reduction"] = (metrics["jitter_reduction_percent"] or 0) >= 35
        gates["same_crop_marker"] = (metrics["marker"]["reduction_percent"] or 0) >= 25
    if metrics["scenario"] == "deliberate":
        slope = metrics["deliberate_roll_deg_s"]
        gates["deliberate_slope_preservation"] = abs(slope["expected"] - slope["stabilized"]) <= 0.15
    result = {"acceptance": "PASS" if all(gates.values()) else "FAIL", "checks": gates}
    write_json(target / "embedded_acceptance.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("360p", "540p", "720p"), required=True)
    parser.add_argument("--library", type=Path, default=Path("build/day2/libevs_gpu.so"))
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run one pre-rig workload")
    run.add_argument("mode", type=Mode, choices=list(Mode))
    run.add_argument("output", type=Path)
    run.add_argument("--dataset", type=Path)
    run.add_argument("--seconds", type=int, default=5)
    run.add_argument("--calibration", type=Path)
    run.add_argument("--sensors", choices=("camera", "imu", "both"), default="both")
    run.add_argument("--without-encoder", action="store_true")
    run.add_argument("--preview", action="store_true")
    run.add_argument("--direct-preview", action="store_true")
    run.add_argument("--no-rotate", action="store_true")
    run.add_argument("--overload-ms", type=float, default=0)
    run.add_argument("--paced", action="store_true")
    run.add_argument("--geometry-only", action="store_true")
    run.add_argument("--cpu-reference", action="store_true")
    run.add_argument("--allow-host-renderer", action="store_true")
    equivalent = sub.add_parser("equivalence")
    equivalent.add_argument("output", type=Path)
    equivalent.add_argument("--allow-host-renderer", action="store_true")
    marker = sub.add_parser("encoder-marker")
    marker.add_argument("output", type=Path)
    check = sub.add_parser("synthetic-check")
    check.add_argument("dataset", type=Path)
    check.add_argument("output", type=Path)

    args = parser.parse_args()
    profile_files = [Path(f"configs/{args.profile}.toml"), Path("configs/imu-mpu6050.toml")]
    profile = load_config(Path("configs/default.toml"), *profile_files)
    size = (profile["camera"]["width"], profile["camera"]["height"])
    stop = Event()
    if args.command == "run":
        signal.signal(signal.SIGINT, lambda _signal, _frame: stop.set())
    created = False
    try:
        cv2.setNumThreads(1)
        if args.command == "equivalence":
            report = validate_geometry(args.library, size, args.output, require_v3d=not args.allow_host_renderer)
        elif args.command == "encoder-marker":
            report = encode_marker(args.library, size, args.output, fps=profile["camera"]["target_fps"],
                                   bitrate=profile["encode"]["bitrate_bps"])
        elif args.command == "synthetic-check":
            report = validate_embedded_replay(args.dataset, args.output)
        else:
            guard_mode(args.mode, size=size, calibration=args.calibration)
            args.output.mkdir(parents=True, exist_ok=False)
            created = True
            if args.mode == Mode.SYNTHETIC_REPLAY:
                if not args.dataset:
                    raise ValueError("SYNTHETIC_REPLAY requires --dataset")
                if args.preview or args.direct_preview or args.overload_ms:
                    raise ValueError("Use live diagnostics for preview and deliberate overload")
                report = run_synthetic(
                    args.dataset, args.output, profile, library=args.library,
                    backend="cpu_reference" if args.cpu_reference else "egl_gles",
                    encoded=not args.without_encoder and not args.cpu_reference, paced=args.paced,
                    geometry_only=args.geometry_only, allow_host_renderer=args.allow_host_renderer, stop=stop,
                )
            else:
                if args.dataset or args.paced or args.geometry_only or args.allow_host_renderer or args.cpu_reference:
                    raise ValueError("Synthetic benchmark options are unavailable in live modes")
                report = run_live(
                    args.output, profile, library=args.library, diagnostic=args.mode == Mode.LIVE_DIAGNOSTIC_WARP,
                    duration_s=args.seconds, sensors=args.sensors, encoder=not args.without_encoder,
                    preview=args.preview, direct_preview=args.direct_preview, rotate_180=not args.no_rotate,
                    overload_ms=args.overload_ms, stop=stop,
                )
            write_json(args.output / "report.json", report)
        print(f"{args.output}: {report['acceptance']}")
        if report["acceptance"] == "FAIL":
            parser.exit(1)
    except BlockedMode as error:
        parser.exit(2, f"{error}\n")
    except Exception as error:
        # Keep local logs and partial media if a runtime or validation stage failed.
        if created:
            write_json(args.output / "failure.json", {
                "acceptance": "FAIL", "error": str(error), "cause": repr(error.__cause__),
            })
        parser.exit(1, f"Day 2 workload failed: {error}\n")


if __name__ == "__main__":
    main()
