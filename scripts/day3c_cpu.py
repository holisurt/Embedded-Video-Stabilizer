"""C03 CPU replay with a sealed measured-calibration boundary and a synthetic demo."""

import argparse
from bisect import bisect_left, bisect_right
from pathlib import Path

import cv2

from embedded_video_stabilizer import c03, c03_fixture, day3, temporary_rig as roll
from embedded_video_stabilizer.calibration import validate_calibration
from embedded_video_stabilizer.imu import IMU_GAP_NS, GyroSample, GyroSeries
from embedded_video_stabilizer.recording import ReplayDataset, load_replay, read_json, staged_directory
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, TimestampQuality
from scripts import c02_rotation, day3c_extrinsics as c02


def accepted_extrinsics(bundle: Path, intrinsics: dict) -> tuple[str, dict]:
    """Require an intact C02 validation artifact from the accepted C01 camera."""
    try:
        seal = c02.c02_bundle(bundle, "validate")
        data = read_json(bundle / "extrinsics.json")
        report = read_json(bundle / "metrics.json")
    except FileNotFoundError as error:
        raise day3.Blocked("C03 measured replay requires the complete sealed PASS C02 validation bundle") from error
    if (data.get("artifact_type") != c02.ARTIFACT or data.get("schema_version") != 1
            or data.get("c02_validation") != "PASS" or data.get("diagnostic_only")
            or data.get("c01_manifest_sha256") != c02.C01_MANIFEST
            or data.get("camera_signature") != intrinsics["camera_signature"]
            or data.get("axes") != c02.AXES or data.get("clocks") != c02.CLOCKS
            or data.get("thresholds") != c02_rotation.LIMITS or report.get("thresholds") != c02_rotation.LIMITS
            or data.get("search_offsets_ns") != list(c02_rotation.OFFSETS_NS)
            or type(data.get("offset_ns")) is not int or data["offset_ns"] not in c02_rotation.OFFSETS_NS
            or report.get("failed_gates") != [] or report.get("diagnostic_only")
            or c02_rotation.residual_gates(report["frozen_residual"])
            or not data.get("frozen_c02_manifest_sha256")
            or data["frozen_c02_manifest_sha256"] != report.get("frozen_c02_manifest_sha256")
            or not data.get("holdout_source") or data["holdout_source"] != report.get("holdout_source")):
        raise ValueError("C03 measured replay requires a matching PASS C02 validation artifact")
    return seal, data


def measured_replay(capture: Path, role: str, c01_bundle: Path, c02_bundle: Path) -> ReplayDataset:
    intrinsics = c02.accepted_intrinsics(c01_bundle)
    validation_seal, extrinsics = accepted_extrinsics(c02_bundle, intrinsics)
    frozen_seal = extrinsics["frozen_c02_manifest_sha256"] if role == "holdout" else None
    take, capture_seal = c02.sealed_take(capture, role, frozen_seal)
    info = c02.inspect_take(take, intrinsics["camera_signature"])
    if (info["exposure_profile"] != c02.recorded_exposure_profile(extrinsics)
            or take.metadata["day3"]["native_imu_sha256"] != extrinsics["native_imu_sha256"]):
        raise ValueError("C03 capture must match the validated C02 exposure profile and native IMU binary")
    session = take.metadata["session"]
    offset = extrinsics["offset_ns"]
    camera_ns = take.frame_times
    imu_ns = take.imu_times
    left = bisect_right(imu_ns, camera_ns[0] - offset) - 1
    right = bisect_left(imu_ns, camera_ns[-1] - offset) + 1
    if not any(a <= left < right <= b for a, b in take.sections):
        raise ValueError("C03 capture lacks a contiguous IMU window at the validated offset")
    camera_clock = ClockDomain("camera", "boottime", session, 0, "libcamera SensorTimestamp", TimestampQuality.SENSOR)
    imu_clock = ClockDomain("imu", "boottime", session, 0, "observed MPU6050 data-ready", TimestampQuality.HOST_POLL)
    gyro = GyroSeries(imu_clock, tuple(GyroSample(i, t, tuple(w)) for i, (t, w) in enumerate(
        zip(imu_ns[left:right], take.rates[left:right], strict=True))), IMU_GAP_NS - 1)
    cal = validate_calibration({
        "schema_version": 1, "status": "measured", "image_size_px": intrinsics["image_size"],
        "K": intrinsics["K"], "D": intrinsics["D"], "distortion_model": "opencv", "R_ci": extrinsics["R_CI"],
        "gyro_bias_rad_s": take.bias.tolist(), "imu_to_camera_offset_ns": offset,
        "provenance": {"session_id": session, "source": f"C01 {c02.C01_MANIFEST}, C02 validation {validation_seal}",
                       "gyro_bias_source": f"sealed capture {capture_seal} startup bias"},
    }, width=roll.SIZE[0], height=roll.SIZE[1], status="measured")
    return ReplayDataset({"session_id": session, "source": {
        "capture_manifest_sha256": capture_seal, "c01_manifest_sha256": c02.C01_MANIFEST,
        "c02_validation_manifest_sha256": validation_seal, "c02_calibration_capture_profile": info["exposure_profile"],
    }}, cal, camera_ns, gyro, ClockAlignment(imu_clock, camera_clock, offset), roll.FRAME_GAP_NS)


def replay_synthetic(dataset: Path, target: Path) -> dict:
    info = read_json(dataset / "metadata.json")
    width, height = info["image_size_px"]
    fps = info["fps"]
    config = {"camera": {"width": width, "height": height, "target_fps": fps}, "runtime": {"mode": "synthetic"}}
    replay = load_replay(dataset, config, allow_distorted=True)
    return c03.stabilize(replay, dataset / "raw.mp4", target, fps=fps)


def demo(target: Path, *, scenario: str, offset_us: int, size: tuple[int, int], seconds: int, seed: int) -> dict:
    with staged_directory(target) as stage:
        dataset = stage / "fixture"
        output = stage / "result"
        c03_fixture.generate_fixture(dataset, scenario=scenario, size=size, fps=30, seconds=seconds,
                                     seed=seed, offset_ns=offset_us * 1000)
        replay_synthetic(dataset, output)
        report = c03_fixture.evaluate_fixture(dataset, output)
        (stage / "SHA256SUMS").write_text(day3.evidence_manifest(stage), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    fixture = commands.add_parser("demo", help="Generate, stabilize and evaluate an analytic synthetic clip")
    fixture.add_argument("output", type=Path)
    fixture.add_argument("--scenario", choices=c03_fixture.SCENARIOS, default="xyz")
    fixture.add_argument("--offset-us", type=int, default=7250)
    fixture.add_argument("--size", type=int, nargs=2, metavar=("WIDTH", "HEIGHT"), default=(960, 540))
    fixture.add_argument("--seconds", type=int, default=5)
    fixture.add_argument("--seed", type=int, default=16)
    synthetic = commands.add_parser("synthetic", help="Stabilize an existing synthetic dataset")
    synthetic.add_argument("dataset", type=Path)
    synthetic.add_argument("output", type=Path)
    measured = commands.add_parser("measured", help="Replay a sealed C02 capture using PASS validation")
    measured.add_argument("capture", type=Path)
    measured.add_argument("output", type=Path)
    measured.add_argument("--role", choices=c02.ROLES, default="estimate-a")
    measured.add_argument("--c01", type=Path, required=True)
    measured.add_argument("--c02", type=Path, required=True)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    try:
        inputs = (value.resolve() for key, value in vars(args).items() if key != "output" and isinstance(value, Path))
        if (any(args.output.resolve().is_relative_to(path) for path in inputs)
                or any((parent / "SHA256SUMS").is_file() for parent in args.output.resolve().parents)):
            raise ValueError("Choose a C03 output outside input bundles and sealed evidence")
        if args.command == "demo":
            result = demo(args.output, scenario=args.scenario, offset_us=args.offset_us, size=tuple(args.size),
                          seconds=args.seconds, seed=args.seed)
            print(f"{result['status']} {args.output / 'result' / 'metrics.json'}")
            if result["status"] != "PASS":
                parser.exit(1)
        elif args.command == "synthetic":
            report = replay_synthetic(args.dataset, args.output)
            print(f"{args.output}: {report['frames']} synthetic frames")
        else:
            replay = measured_replay(args.capture, args.role, args.c01, args.c02)
            report = c03.stabilize(replay, args.capture / "raw.mp4", args.output, fps=roll.FPS)
            print(f"{args.output}: {report['frames']} measured frames")
    except (KeyError, OSError, TypeError, ValueError, RuntimeError, cv2.error) as error:
        parser.exit(1, f"C03 replay failed: {error}\n")


if __name__ == "__main__":
    main()
