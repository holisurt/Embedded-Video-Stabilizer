"""Operator-controlled Prototype V1 roll experiments and offline analysis."""

import argparse
from collections.abc import Callable
import csv
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from threading import Event

import cv2
import numpy as np

from embedded_video_stabilizer import temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource
from embedded_video_stabilizer.encode.i420 import I420Converter
from embedded_video_stabilizer.imu.live_capture import logged_imu, stationary_window, validate_stationary_window
from embedded_video_stabilizer.recording import profile_git_state, read_json, write_json

PROTOCOL = "day3_prototype_v1_roll_v1"
EXPERIMENT_IDS = {
    "native-preview-probe": "D3B-NATIVE-PREVIEW-PROBE",
    "native-gpu-baseline": "D3B-NATIVE-GPU-BASELINE",
    "native-gpu-reference": "D3B-NATIVE-GPU-REFERENCE",
    "native-gpu-motion": "D3B-NATIVE-GPU-MOTION",
    "native-gpu-verify-motion": "D3B-NATIVE-GPU-VERIFY-MOTION",
    "native-gpu-quality": "D3B-NATIVE-GPU-QUALITY",
    "native-gpu-evaluate": "D3B-NATIVE-GPU-EVALUATE",
    "native-gpu-preview-stationary": "D3B-NATIVE-GPU-PREVIEW-STATIONARY",
    "native-gpu-demo": "D3B-NATIVE-GPU-DEMO",
    "native-gpu-evaluate-demo": "D3B-NATIVE-GPU-EVALUATE-DEMO",
    "native-time-estimate-a": "D3B-NATIVE-TIME-A",
    "native-time-estimate-b": "D3B-NATIVE-TIME-B",
    "native-time-holdout": "D3B-NATIVE-TIME-HOLDOUT",
    "native-time-estimate": "D3B-NATIVE-TIME-ESTIMATE",
    "native-time-freeze": "D3B-NATIVE-TIME-FREEZE",
    "native-time-qualify": "D3B-NATIVE-TIME-QUALIFY",
    "preflight": "D3-PREFLIGHT-001",
    "stationary": "D3-BIAS-001",
    "orientation": "D3-ORIENTATION-001",
    "confirm-orientation": "D3-ORIENTATION-001",
    "calibration": "D3-ROLL-CAPTURE-001",
    "fit": "D3-ROLL-FIT-001",
    "evaluation": "D3-EVAL-CAPTURE-001",
    "evaluate": "D3-OFFLINE-001",
    "live-preflight": "D3B-B04.1",
    "live-stationary": "D3B-B04.2",
    "live-roll": "D3B-B04.3",
    "live-sustain": "D3B-B04.4",
    "live-diag-imu-only": "D3B-B04-IMU-DIAG",
    "live-diag-camera-imu": "D3B-B04-IMU-DIAG",
    "live-diag-camera-imu-gpu": "D3B-B04-IMU-DIAG",
    "live-native-stationary": "D3B-B04-FIX-NATIVE-STATIONARY",
    "live-screening": "D3B-B04-FIX-SCREENING",
}
CAPTURE_PHASES = (
    "Keep the rig stationary for startup bias and the first 4 seconds of video. "
    "At BEGIN_GENTLE_ROLL, roll about the camera optical axis with variable direction and cadence for 12 seconds. "
    "At STOP_MOTION, hold still for the final 4 seconds and through CAPTURE_FINISHED."
)


class Blocked(RuntimeError):
    """An experiment prerequisite is unavailable."""


def require_local_confirmation(token: str) -> None:
    """Read explicit acknowledgement from the foreground operator terminal."""
    if not sys.stdin.isatty():
        raise Blocked("Use a local Pi terminal. Piped or redirected confirmation is unavailable.")
    print(f"Type {token} and press Enter to proceed.", flush=True)
    try:
        answer = input()
    except (EOFError, KeyboardInterrupt) as error:
        raise Blocked("Operator confirmation was cancelled") from error
    if answer.strip() != token:
        raise Blocked("Operator confirmation was declined")


def require_ready(objective: str, duration: str, phases: str) -> None:
    print(f"{objective}\nExpected duration: {duration}\n{phases}", flush=True)
    print("Confirm the selected Prototype V1 is secure, the fan is off, and the rig is ready.", flush=True)
    require_local_confirmation("READY")


def require_pi() -> str:
    model_path = Path("/proc/device-tree/model")
    if not model_path.is_file():
        raise Blocked("Raspberry Pi 4 device-tree model unavailable")
    model = model_path.read_text().rstrip("\0")
    if not model.startswith("Raspberry Pi 4 Model B") or platform.machine() != "aarch64":
        raise Blocked("This hardware profile requires a Raspberry Pi 4 Model B with an ARM64 OS")
    source = profile_git_state()
    if not source["revision"] or source["working_tree_dirty"]:
        raise Blocked("Use a committed Day 3 checkout or the reviewed Pi deployment directory")
    return model


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def evidence_manifest(path: Path) -> str:
    return "".join(
        f"{digest(item)}  {item.relative_to(path).as_posix()}\n"
        for item in sorted(path.rglob("*")) if item.is_file() and item != path / "SHA256SUMS"
    )


def run_experiment(
    target: Path, name: str, action: Callable[[Path], dict], *, inputs: dict | None = None,
) -> str:
    """Reserve a fresh directory and seal results or partial evidence after cleanup."""
    try:
        target.mkdir(parents=True, exist_ok=False)
    except FileExistsError as error:
        raise Blocked(f"Choose a fresh output directory: {target}") from error
    write_json(target / "experiment.json", {
        "protocol": PROTOCOL, "command": name, "experiment_id": EXPERIMENT_IDS[name],
        "started_utc": datetime.now(timezone.utc).isoformat(), "git": profile_git_state(),
        "runtime": {"python": platform.python_version(), "opencv": cv2.__version__, "numpy": np.__version__},
        "inputs": inputs or {},
    })
    try:
        summary = action(target)
        status = summary.get("acceptance", "PASS")
    except (Blocked, ModuleNotFoundError, PermissionError, FileNotFoundError) as error:
        status, summary = "BLOCKED", {"reason": error_description(error)}
    except KeyboardInterrupt:
        status, summary = "FAIL", {"reason": "Operator interrupted the experiment"}
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError, cv2.error) as error:
        status, summary = "FAIL", {"reason": error_description(error)}
    write_json(target / "outcome.json", {"status": status, "summary": summary})
    (target / "SHA256SUMS").write_text(evidence_manifest(target), encoding="utf-8")
    print(f"{status} {EXPERIMENT_IDS[name]} {target}", flush=True)
    print(json.dumps(summary, indent=2, allow_nan=False), flush=True)
    return status


def error_description(error: BaseException | None) -> str:
    details = []
    while error is not None:
        details.append(str(error) or type(error).__name__)
        error = error.__cause__
    return " | ".join(details)


def checked_evidence(path: Path, name: str, *, current_revision: bool = False) -> str:
    if not (path / "SHA256SUMS").is_file():
        raise Blocked(f"Complete {name} evidence is required at {path}")
    manifest = (path / "SHA256SUMS").read_text(encoding="utf-8")
    if manifest != evidence_manifest(path):
        raise ValueError(f"Evidence SHA-256 mismatch at {path}")
    experiment = read_json(path / "experiment.json")
    if experiment["protocol"] != PROTOCOL or experiment["command"] != name:
        raise Blocked(f"Expected Prototype V1 {name} evidence at {path}")
    if read_json(path / "outcome.json")["status"] != "PASS":
        raise Blocked(f"{name} must pass before its evidence can be used")
    if current_revision and experiment["git"]["revision"] != profile_git_state()["revision"]:
        raise Blocked(f"Repeat {name} with the current Pi deployment revision")
    return sha256(manifest.encode()).hexdigest()


def preflight(target: Path, *, verify_transform: bool = False,
              observe: Callable[[CameraFrame], None] | None = None) -> dict:
    model = require_pi()
    tools = ("ffmpeg", "ffprobe")
    missing = [tool for tool in tools if not shutil.which(tool)]
    if missing:
        raise Blocked(f"Missing programs: {', '.join(missing)}")
    if shutil.disk_usage(target).free < 256 * 1024**2:
        raise Blocked("At least 256 MiB of free recording space is required")
    for node in ("/dev/i2c-1", "/dev/video11"):
        if not os.access(node, os.R_OK | os.W_OK):
            raise Blocked(f"Read/write access required on {node}")
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
                              text=True, check=True, timeout=10).stdout
    if "h264_v4l2m2m" not in encoders:
        raise Blocked("FFmpeg h264_v4l2m2m encoder unavailable")
    i420_backend = os.environ.get("EVS_I420_BACKEND", "opencv")
    try:
        I420Converter(roll.SIZE, i420_backend)
    except (OSError, AttributeError, ValueError) as error:
        raise Blocked(f"Selected I420 backend {i420_backend} is unavailable") from error
    if shutil.which("vcgencmd"):
        throttle = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True,
                                  text=True, timeout=10)
        (target / "throttling.txt").write_text(throttle.stdout + throttle.stderr, encoding="utf-8")
    print("CUE START_STATIONARY", flush=True)
    with (target / "frames.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(roll.CAM_HEADER)

        def record(frame: CameraFrame, status: str) -> None:
            writer.writerow(roll.camera_observation_row(frame, status))
            if observe is not None:
                observe(frame)

        camera_and_imu = roll.preflight(0, observe=record, verify_transform=verify_transform)
    print("CUE CAPTURE_FINISHED", flush=True)
    result = {"model": model, "architecture": platform.machine(), "fan_off_operator_confirmed": True,
              "camera_and_imu": camera_and_imu, "encoder_inventory": "h264_v4l2m2m /dev/video11",
              "i420_backend": i420_backend,
              "camera_rotation_validation": "UNVERIFIED"}
    write_json(target / "preflight.json", result)
    return result


def stationary(target: Path) -> dict:
    require_pi()
    settings = roll.roll_config()["imu"]
    print("CUE BIAS_STATIONARY", flush=True)
    with logged_imu(target, settings, timing=False, batch=True) as imu:
        window = stationary_window(imu, Event())
    if imu.error is not None or imu.dropped:
        raise RuntimeError("Stationary recording has IMU acquisition error or queue loss") from imu.error
    if window is None:
        raise RuntimeError("Stationary recording interrupted")
    print("CUE CAPTURE_FINISHED", flush=True)
    rates = np.array([sample.omega_rad_s for sample in window])
    accel_g = np.linalg.norm([sample.raw_counts[:3] for sample in window], axis=1) / 16384
    intervals = np.diff([sample.ready_observed_ns for sample in window])
    stats = {
        "first_sample_id": window[0].sample_id, "last_sample_id": window[-1].sample_id,
        "window_samples": len(window), "max_observed_interval_ns": int(intervals.max()),
        "gyro_mean_rad_s": rates.mean(axis=0).tolist(), "gyro_std_rad_s": rates.std(axis=0).tolist(),
        "accel_magnitude_mean_g": float(accel_g.mean()), "accel_magnitude_std_g": float(accel_g.std()),
    }
    write_json(target / "stationary-window.json", stats)
    result = stats | validate_stationary_window(window, "Prototype V1 standalone stationary validation")
    write_json(target / "bias.json", result)
    return result


def orientation(target: Path, rotate: int) -> dict:
    require_pi()
    print("CUE START_STATIONARY", flush=True)
    count = 0
    previous = None
    with (target / "frames.csv").open("x", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(roll.CAM_HEADER)
        with CameraSource(roll.SIZE, fps=roll.FPS, capacity=24, rotate_180=rotate == 180,
                          observe=lambda frame, status: writer.writerow(roll.camera_observation_row(frame, status)),
                          limit_frames=2*roll.FPS) as camera:
            for frame in camera.frames():
                roll.validate_camera_frame(frame, count, previous)
                previous = frame
                count += 1
    print("CUE CAPTURE_FINISHED", flush=True)
    if previous is None or count != 2*roll.FPS or camera.dropped:
        raise RuntimeError("Incomplete orientation snapshot")
    if not cv2.imwrite(str(target / "orientation.png"), previous.pixels[:, :, :3]):
        raise OSError("Could not save orientation image")
    result = {
        "camera_signature": roll.stream_signature(rotate, camera.configuration, str(previous.scaler_crop)),
        "sensor_ns": previous.sensor_timestamp_ns, "exposure_us": previous.exposure_us,
        "observed_ns": previous.host_observation_ns, "camera_sequence": previous.camera_sequence,
        "timestamp_clock": "CLOCK_BOOTTIME", "visual_confirmation": "UNVERIFIED",
    }
    write_json(target / "orientation.json", result)
    return result


def confirm_orientation(target: Path, source: Path, manifest_hash: str) -> dict:
    record = read_json(source / "orientation.json")
    result = {"camera_signature": record["camera_signature"], "snapshot_manifest_sha256": manifest_hash,
              "snapshot_sha256": digest(source / "orientation.png"), "visual_confirmation": "PASS"}
    write_json(target / "orientation-confirmed.json", result)
    return result


def compatible_fit(result: dict, camera_signature: dict, orientation_hash: str) -> None:
    if (result["status"] != roll.LABEL or result["day3"]["protocol"] != PROTOCOL
            or result["camera_signature"] != camera_signature
            or result["day3"]["orientation_manifest_sha256"] != orientation_hash):
        raise Blocked("A fit from this Prototype V1 orientation confirmation is required")


def record_roll(target: Path, args: argparse.Namespace) -> str:
    require_pi()
    bias_hash = checked_evidence(args.stationary, "stationary", current_revision=True)
    orientation_hash = checked_evidence(args.orientation, "confirm-orientation", current_revision=True)
    signature = read_json(args.orientation / "orientation-confirmed.json")["camera_signature"]
    config = roll.roll_config()
    provenance = {
        "protocol": PROTOCOL, "prototype": "cardboard Prototype V1", "fan_off_operator_confirmed": True,
        "git": profile_git_state(), "stationary_manifest_sha256": bias_hash,
        "orientation_manifest_sha256": orientation_hash,
        "camera_profile": config["camera"], "imu_profile": config["imu"],
        "raw_encoder": {"codec": "h264_v4l2m2m", "device": "/dev/video11", "bitrate_bps": config["encode"]["bitrate_bps"]},
        "i420_backend": os.environ.get("EVS_I420_BACKEND", "opencv"),
    }
    if args.purpose == "evaluation":
        if args.fit is None:
            raise Blocked("Evaluation recording requires --fit from a passing calibration analysis")
        fit_hash = checked_evidence(args.fit, "fit")
        result = read_json(args.fit / "fit.json")
        compatible_fit(result, signature, orientation_hash)
        provenance.update(fit_manifest_sha256=fit_hash, offset_ns=result["offset_ns"])
    elif args.fit is not None:
        raise Blocked("Calibration recording takes no --fit argument")
    rotate = signature["rotation"]
    require_ready(f"{args.purpose.title()} roll recording at 960x540 and 30 FPS, camera rotation {rotate} degrees.",
                  "About 23 seconds of acquisition, followed by hardware video verification.", CAPTURE_PHASES)
    return run_experiment(target, args.purpose, lambda path: roll.capture_into(
        path, args.purpose, rotate, expected_camera=signature, provenance=provenance,
    ), inputs=provenance)


def fit(target: Path, source: Path, manifest_hash: str) -> dict:
    take = roll.read_take(source, "calibration")
    result = roll.fit_roll(take)
    result["day3"] = {
        "protocol": PROTOCOL, "calibration_capture_manifest_sha256": manifest_hash,
        "orientation_manifest_sha256": take.metadata["day3"]["orientation_manifest_sha256"],
        "capture_git": take.metadata["day3"]["git"], "stationary_bias": take.metadata["bias"],
        "analysis_git": profile_git_state(),
        "limitations": "Provisional optical-axis fit and effective signed offset for this mount and profile.",
    }
    write_json(target / "fit.json", result)
    return result


def evaluate(target: Path, source: Path, calibration: Path, fit_hash: str, source_hash: str) -> dict:
    take = roll.read_take(source, "evaluation")
    source_info = take.metadata["day3"]
    provisional = read_json(calibration / "fit.json")
    compatible_fit(provisional, roll.camera_signature(take), source_info["orientation_manifest_sha256"])
    if source_info["fit_manifest_sha256"] != fit_hash:
        raise Blocked("Use the same sealed fit that authorized the independent evaluation recording")
    result = roll.evaluate(source, calibration / "fit.json", target / "result")
    write_json(target / "provenance.json", {
        "protocol": PROTOCOL, "evaluation_capture_manifest_sha256": source_hash,
        "fit_manifest_sha256": fit_hash, "capture_git": source_info["git"], "analysis_git": profile_git_state(),
    })
    return result


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "stationary", "orientation", "confirm-orientation", "capture", "fit", "evaluate"):
        command = commands.add_parser(name)
        if name == "capture":
            command.add_argument("purpose", choices=("calibration", "evaluation"))
            command.add_argument("--stationary", type=Path, required=True)
            command.add_argument("--orientation", type=Path, required=True)
            command.add_argument("--fit", type=Path)
        if name == "orientation":
            command.add_argument("--rotate", type=int, choices=(0, 180), required=True)
        if name in ("confirm-orientation", "fit", "evaluate"):
            command.add_argument("source", type=Path)
        if name == "evaluate":
            command.add_argument("calibration", type=Path)
        command.add_argument("output", type=Path)
    return parser.parse_args(argv)


def dispatch(args: argparse.Namespace) -> str:
    command, target = args.command, args.output
    if command == "capture":
        return record_roll(target, args)
    if command == "preflight":
        require_ready("Probe the 540p30 camera, MPU6050 and encoder inventory.", "About 1–5 seconds.",
                      "Hold stationary throughout the 15-frame camera probe. No motion phase.")
        return run_experiment(target, command, preflight)
    if command == "stationary":
        require_ready("Validate stationary MPU6050 startup bias.", "About 2 seconds.",
                      "Keep still throughout the warmup and 200-sample window. No motion phase.")
        return run_experiment(target, command, stationary)
    if command == "orientation":
        require_ready(f"Save an orientation inspection frame with rotation {args.rotate} degrees.", "About 2 seconds.",
                      "Keep the rig stationary facing an upright reference in the scene. No motion phase.")
        return run_experiment(target, command, lambda path: orientation(path, args.rotate), inputs={"rotate": args.rotate})
    if command == "confirm-orientation":
        source_hash = checked_evidence(args.source, "orientation", current_revision=True)
        print(f"Inspect {args.source / 'orientation.png'} and confirm that the scene is upright.", flush=True)
        require_local_confirmation("UPRIGHT")
        return run_experiment(target, command, lambda path: confirm_orientation(path, args.source, source_hash))
    if command == "fit":
        source_hash = checked_evidence(args.source, "calibration")
        return run_experiment(target, command, lambda path: fit(path, args.source, source_hash),
                              inputs={"calibration_capture_manifest_sha256": source_hash})
    source_hash = checked_evidence(args.source, "evaluation")
    fit_hash = checked_evidence(args.calibration, "fit")
    return run_experiment(target, command, lambda path: evaluate(path, args.source, args.calibration, fit_hash, source_hash),
                          inputs={"evaluation_capture_manifest_sha256": source_hash, "fit_manifest_sha256": fit_hash})


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    cv2.setNumThreads(1)
    try:
        status = dispatch(args)
    except (Blocked, PermissionError, FileNotFoundError) as error:
        print(f"BLOCKED {error_description(error)}", flush=True)
        status = "BLOCKED"
    except (KeyboardInterrupt, OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        print(f"FAIL {error_description(error)}", flush=True)
        status = "FAIL"
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]


if __name__ == "__main__":
    raise SystemExit(main())
