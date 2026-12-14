"""Run the Project 16 offline CPU pipeline from the command line."""

import argparse
from collections import deque
from itertools import zip_longest
import platform
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.recording import (
    SOFTWARE_ENCODER, decode_video, frame_pts_ns, load_replay, profile_git_state,
    software_writer, staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import integrate_gyro
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother, SmoothedOrientation
from embedded_video_stabilizer.stab.warp import rotation_warp, warp_cpu
from embedded_video_stabilizer.synthetic import SCENARIOS, generate_dataset

DIAGNOSTIC_HEADER = (
    "frame_id", "timestamp_ns", "container_pts_ns",
    "measured_w", "measured_x", "measured_y", "measured_z",
    "smoothed_w", "smoothed_x", "smoothed_y", "smoothed_z",
    "invalid_fraction",
)


def stabilize(dataset: Path, target: Path, config: dict) -> dict:
    started = perf_counter()
    replay = load_replay(dataset, config)
    cal = replay.calibration
    trajectory = integrate_gyro(replay.gyro, replay.alignment, R_ci=cal.R_ci, bias=cal.bias)
    poses = trajectory.at(replay.frame_timestamps_ns, clock=replay.alignment.camera,
                          max_gap_ns=replay.max_frame_gap_ns)
    settings = config["stabilization"]
    capacity = config["runtime"]["frame_queue_capacity"]
    smoother = OrientationSmoother(lookahead_frames=settings["lookahead_frames"],
                                   strength=settings["strength"], queue_capacity=capacity)
    crop = settings["crop_zoom"]
    frames = deque()
    diagnostics = []
    fps = config["camera"]["target_fps"]
    size = cal.image_size_px
    with staged_directory(target) as stage:
        with software_writer(stage / "stabilized.mp4", fps, size) as writer:
            def emit(result: SmoothedOrientation) -> None:
                fid, frame = frames.popleft()
                if fid != result.frame_id:
                    raise RuntimeError("Frame and orientation queue lineage differ")
                request = rotation_warp(cal, result.measured, result.smoothed, zoom=crop)
                output, mask = warp_cpu(frame, request)
                writer.write(output)
                diagnostics.append((fid, poses.timestamps_ns[fid], frame_pts_ns(fid, fps),
                                    *result.measured, *result.smoothed, float((~mask).mean())))
                if fid == len(poses.timestamps_ns) // 2:
                    if not cv2.imwrite(str(stage / "valid_mask.png"), mask.astype(np.uint8) * 255):
                        raise OSError("Could not write representative valid mask")

            for fid, (frame, pose) in enumerate(zip_longest(
                decode_video(dataset / "raw.mp4", fps, size), poses.quaternions
            )):
                if frame is None or pose is None:
                    raise ValueError("Decoded raw frame count differs from the timestamp stream")
                if len(frames) >= capacity:
                    raise RuntimeError("Offline raw frame queue overflow")
                frames.append((fid, frame))
                result = smoother.push(pose)
                if result is not None:
                    emit(result)
            for result in smoother.drain():
                emit(result)
        if frames or len(diagnostics) != len(poses.timestamps_ns):
            raise RuntimeError("Stabilization did not emit each input frame")
        write_rows(stage / "orientations.csv", DIAGNOSTIC_HEADER, diagnostics)
        elapsed = perf_counter() - started
        report = {
            "schema_version": 1, "session_id": replay.metadata["session_id"],
            "status": replay.metadata["status"], "encoding": SOFTWARE_ENCODER, "config": config,
            "git": profile_git_state(), "python": platform.python_version(), "platform": platform.platform(),
            "numpy": np.__version__, "opencv": cv2.__version__, "processing_wall_s": elapsed,
            "processing_frames_per_s": len(diagnostics) / elapsed,
            "input_frames": len(poses.timestamps_ns), "emitted_frames": len(diagnostics),
            "dropped_frames": 0, "rejected_frames": 0, "peak_pending_frames": smoother.peak_pending,
            "input_imu_samples": len(replay.gyro.samples), "imu_to_camera_offset_ns": cal.imu_to_camera_offset_ns,
            "camera_frame_coverage_ns": [poses.timestamps_ns[0], poses.timestamps_ns[-1]],
            "mapped_imu_coverage_ns": [trajectory.timestamps_ns[0], trajectory.timestamps_ns[-1]],
        }
        write_json(stage / "processing.json", report)
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--defaults", type=Path, default=Path("configs/default.toml"))
    parser.add_argument("--overlay", type=Path, action="append", default=[])
    commands = parser.add_subparsers(dest="command", required=True)
    generate = commands.add_parser("generate", help="Generate a deterministic synthetic dataset")
    generate.add_argument("dataset", type=Path)
    generate.add_argument("--scenario", choices=SCENARIOS, default="shake")
    generate.add_argument("--seed", type=int, default=16)
    generate.add_argument("--seconds", type=int, default=5)
    process = commands.add_parser("stabilize", help="Stabilize a synchronized dataset")
    process.add_argument("dataset", type=Path)
    process.add_argument("output", type=Path)
    evaluate = commands.add_parser("evaluate", help="Evaluate two timestamp-matched synthetic clips")
    evaluate.add_argument("dataset", type=Path)
    evaluate.add_argument("output", type=Path)
    evaluate.add_argument("--check", action="store_true", help="Enforce the default Day 1 fixture gates")
    args = parser.parse_args()
    try:
        if args.command == "evaluate":
            from embedded_video_stabilizer.evaluation import evaluate_synthetic

            metrics = evaluate_synthetic(args.dataset, args.output, check=args.check)
            print(f"{args.output / 'metrics.json'}: {metrics['acceptance_status']}")
            if metrics["acceptance_status"] == "FAIL":
                parser.exit(1)
        else:
            config = load_config(args.defaults, *args.overlay)
            if args.command == "generate":
                metadata = generate_dataset(args.dataset, config, scenario=args.scenario,
                                            seed=args.seed, seconds=args.seconds)
                print(f"{args.dataset}: generated {metadata['frame_count']} {args.scenario} frames")
            elif args.command == "stabilize":
                metadata = stabilize(args.dataset, args.output, config)
                print(f"{args.output}: {metadata['emitted_frames']} frames at "
                      f"{metadata['processing_frames_per_s']:.2f} frames/s")
    except (KeyError, OSError, TypeError, ValueError, cv2.error) as error:
        parser.exit(1, f"Offline pipeline failed: {error}\n")


if __name__ == "__main__":
    main()
