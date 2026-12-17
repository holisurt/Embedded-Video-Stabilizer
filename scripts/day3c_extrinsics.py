"""C02 headless native gyro XYZ and checkerboard rotational calibration."""

import argparse
from pathlib import Path
from threading import Event

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame
from embedded_video_stabilizer.imu.live_capture import logged_imu, stationary_window, validate_stationary_window
from embedded_video_stabilizer.recording import decode_video, read_json, rows, write_json
from scripts import c01_model, c02_rotation as rotation, day3c_intrinsics as c01

PROTOCOL = "phase3c-c02-rotational-calibration-v1"
C01_MANIFEST = "08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f"
C01_CHECKPOINT = "3f39238985fd0b874f7748d3ba271b93d9129116"
C01_PI_REVISION = "d7b9d13a1ae0c6de58f3dfb00b02e2bd7540c49b"
SECONDS = 28
CUES = {0: "START_STATIONARY", 3: "ROLL", 8: "PITCH", 13: "YAW", 18: "COORDINATED_XYZ", 25: "STOP_MOTION"}
ROLES = ("estimate-a", "estimate-b", "holdout")
ARTIFACT = "C02_ROTATIONAL_EXTRINSICS_AND_EFFECTIVE_OFFSET"
CLOCKS = {
    "camera": "libcamera SensorTimestamp, CLOCK_BOOTTIME ns",
    "imu": "native MPU6050 data-ready host observation, CLOCK_BOOTTIME ns",
    "offset_equation": "t_camera = t_imu + offset_ns",
}
AXES = {
    "camera": "right-handed: +X image right, +Y image down, +Z forward",
    "imu": "right-handed: native signed MPU6050 register X/Y/Z, rad/s",
    "rotation": "omega_camera = R_CI @ omega_imu",
}


def accepted_intrinsics(path: Path) -> dict:
    if c01.checked_bundle(path, "validate") != C01_MANIFEST:
        raise day3.Blocked("Use the operator-accepted C01 validation seal")
    experiment = read_json(path / "experiment.json")
    intrinsics = read_json(path / "intrinsics.json")
    signature = intrinsics["camera_signature"]
    if (experiment["git"]["revision"] != C01_PI_REVISION
            or intrinsics["c01_intrinsics_validation"] != "PASS"
            or intrinsics["artifact_type"] != "C01_INTRINSICS_ONLY"
            or intrinsics["schema_version"] != 1
            or intrinsics["lens_model"] != "opencv_pinhole_k1_k2_p1_p2_k3"
            or intrinsics["accepted_camera_fit_manifest_sha256"] != c01.FIT_MANIFEST
            or intrinsics["image_size"] != list(roll.SIZE) or signature["size"] != list(roll.SIZE)
            or signature["rotation"] != 0 or signature["main"]["format"] != "XRGB8888"
            or signature["main"]["size"] != list(roll.SIZE) or not signature["sensor"] or not signature["scaler_crop"]
            or c01_model.model_gates(np.asarray(intrinsics["K"], dtype=float), np.asarray(intrinsics["D"], dtype=float))
            or intrinsics["board"] != c01.board_record(intrinsics["board"]["id"], intrinsics["board"]["square_mm"])):
        raise ValueError("Invalid C01 rotation, camera geometry, checkerboard or intrinsics")
    return intrinsics


def c02_bundle(path: Path, command: str) -> str:
    return c01.checked_bundle(path, command, protocol=PROTOCOL)


def preflight(target: Path, intrinsics: dict, library: Path) -> dict:
    last_frame: CameraFrame | None = None

    def observe(frame: CameraFrame) -> None:
        nonlocal last_frame
        last_frame = frame

    inventory = day3.preflight(target, verify_transform=True, observe=observe)
    observations = list(rows(target / "frames.csv"))
    signature = intrinsics["camera_signature"]
    for frame in observations:
        c01.verify_signature(inventory["camera_and_imu"]["camera"], frame["scaler_crop"], signature)
    if last_frame is None:
        raise ValueError("Missing the preflight checkerboard image")
    image = last_frame.pixels[:, :, :3]
    if not cv2.imwrite(str(target / "framing.png"), image):
        raise OSError("Could not save the C02 preflight image")
    corners = c01_model.detect(image)
    if corners is None:
        raise ValueError("Preflight framing did not detect all 54 checkerboard corners")
    print("CUE BIAS_STATIONARY", flush=True)
    with logged_imu(target, roll.roll_config()["imu"], timing=False, batch=True, native_library=library) as imu:
        window = stationary_window(imu, Event())
        bias = validate_stationary_window(window, "C02 preflight")
    if imu.error is not None or imu.dropped or imu.native_overflow:
        raise RuntimeError("Native IMU preflight lost observations") from imu.error
    gaps = np.diff([sample.ready_observed_ns for sample in window])
    rate = float(1e9 / np.mean(gaps))
    if not rotation.LIMITS["min_imu_rate_hz"] <= rate <= rotation.LIMITS["max_imu_rate_hz"]:
        raise ValueError(f"Native IMU preflight cadence is {rate:.3f} Hz")
    summary = {"acceptance": "PASS", "c01_manifest_sha256": C01_MANIFEST, "camera_signature": signature,
               "requested_fps": roll.FPS, "native_imu_sha256": day3.digest(library),
               "imu_hz": rate, "max_interval_ns": int(gaps.max()), "bias": bias, "preview": "disabled",
               "framing_inner_corners": len(corners)}
    write_json(target / "c02-preflight.json", summary)
    return summary


def inspect_take(take: roll.Take, signature: dict) -> dict:
    """Verify active native timing with support for every candidate offset."""
    data = take.metadata
    c01.verify_signature(data["camera"], roll.camera_signature(take)["scaler_crop"], signature)
    bias_start, bias_end = (data["bias"][key] for key in ("first_sample_id", "last_sample_id"))
    if (data["imu_queue_dropped"] or data["native_imu_fifo"]["overflow"]
            or not 0 <= bias_start < bias_end < len(take.imu_times)
            or bias_end - bias_start != 199 or take.imu_times[bias_end] >= take.frame_times[0]
            or not any(a <= bias_start and bias_end < b for a, b in take.sections)
            or not np.allclose(take.rates[bias_start:bias_end+1].mean(axis=0), take.bias, atol=1e-12, rtol=0)):
        raise ValueError("Capture lacks a qualified 200-sample bias window or lost IMU observations")
    first, last = take.frame_times[0], take.frame_times[-1]
    needed_start = first - max(rotation.OFFSETS_NS)
    needed_end = last - min(rotation.OFFSETS_NS)
    if not any(take.imu_times[a] <= needed_start and take.imu_times[b-1] >= needed_end for a, b in take.sections):
        raise ValueError("Active C02 capture has an IMU gap at or above 10 ms or lacks offset padding")
    times = np.asarray(take.imu_times, dtype=np.int64)
    left = np.searchsorted(times, needed_start, side="right") - 1
    right = np.searchsorted(times, needed_end, side="left")
    imu_hz = float((right - left) * 1e9 / (times[right] - times[left]))
    fps = float((len(take.frame_times) - 1) * 1e9 / (last - first))
    if not 29.5 <= fps <= 30.5:
        raise ValueError(f"Camera cadence differs from 30 FPS: {fps:.3f} FPS")
    if not rotation.LIMITS["min_imu_rate_hz"] <= imu_hz <= rotation.LIMITS["max_imu_rate_hz"]:
        raise ValueError(f"Active IMU cadence differs from 200 Hz: {imu_hz:.3f} Hz")
    exposure = [int(row["exposure_us"]) for row in rows(take.path / "frames.csv")]
    return {"frames": len(take.frame_times), "fps": fps, "camera_max_interval_ns": int(max(np.diff(take.frame_times))),
            "imu_mean_hz": imu_hz, "imu_max_interval_ns": int(np.diff(times[left:right+1]).max()),
            "exposure_us_range": [min(exposure), max(exposure)], "camera_queue_dropped": 0,
            "imu_queue_dropped": 0, "preview": "disabled"}


def capture(target: Path, role: str, intrinsics: dict, library: Path, frozen_seal: str | None) -> dict:
    provenance = {"c01_manifest_sha256": C01_MANIFEST, "native_imu_sha256": day3.digest(library),
                  "frozen_c02_manifest_sha256": frozen_seal, "clocks": CLOCKS, "axes": AXES}
    before = {frame_s * roll.FPS: cue for frame_s, cue in CUES.items()}
    signature = intrinsics["camera_signature"]
    roll.capture_into(target, role, 0, native_library=library, capture_label=PROTOCOL, expected_camera=signature,
                      provenance=provenance, seconds=SECONDS, cues=before)
    if day3.digest(library) != provenance["native_imu_sha256"]:
        raise ValueError("Native IMU binary changed during acquisition")
    summary = inspect_take(roll.read_take(target, role, capture_label=PROTOCOL, seconds=SECONDS), signature)
    return {"acceptance": "PASS", **summary}


def vision_take(path: Path, role: str, intrinsics: dict, target: Path, frozen_seal: str | None = None
                ) -> tuple[rotation.Prepared, dict]:
    seal = c02_bundle(path, f"capture-{role}")
    take = roll.read_take(path, role, capture_label=PROTOCOL, seconds=SECONDS)
    info = take.metadata["day3"]
    if (info["c01_manifest_sha256"] != C01_MANIFEST or info["frozen_c02_manifest_sha256"] != frozen_seal
            or info["clocks"] != CLOCKS or info["axes"] != AXES):
        raise ValueError("C02 capture is bound to different intrinsics, clocks, axes or frozen C02 parameters")
    acquisition = inspect_take(take, intrinsics["camera_signature"])
    video = path / "raw.mp4"
    motion, tracking = rotation.track(decode_video(video, roll.FPS, roll.SIZE), take.frame_times, intrinsics)
    write_json(target / f"{role}-poses.json", tracking)
    return rotation.prepare(motion, np.asarray(take.imu_times, dtype=np.int64), take.rates - take.bias), {
        "capture_manifest_sha256": seal, "session_id": take.metadata["session"], "video_sha256": day3.digest(video),
        "imu_sha256": day3.digest(path / "imu.csv"), "native_imu_sha256": info["native_imu_sha256"],
        "acquisition": acquisition,
    }


def check_independence(a: dict, b: dict) -> None:
    if (any(a[key] == b[key] for key in ("capture_manifest_sha256", "session_id", "video_sha256", "imu_sha256"))
            or a["native_imu_sha256"] != b["native_imu_sha256"]):
        raise ValueError("C02 requires independent motion captures with a matching native IMU binary")


def fit(target: Path, a: Path, b: Path, intrinsics: dict) -> dict:
    motion_a, source_a = vision_take(a, "estimate-a", intrinsics, target)
    motion_b, source_b = vision_take(b, "estimate-b", intrinsics, target)
    check_independence(source_a, source_b)
    candidate, report = rotation.fit((motion_a, motion_b))
    write_json(target / "metrics.json", report | {"thresholds": rotation.LIMITS})
    if not report["failed_gates"]:
        write_json(target / "frozen.json", candidate | {
            "artifact_type": ARTIFACT, "schema_version": 1, "clocks": CLOCKS, "axes": AXES,
            "c01_manifest_sha256": C01_MANIFEST, "c01_checkpoint": C01_CHECKPOINT, "c01_pi_revision": C01_PI_REVISION,
            "camera_signature": intrinsics["camera_signature"], "native_imu_sha256": source_a["native_imu_sha256"],
            "search_offsets_ns": list(rotation.OFFSETS_NS), "thresholds": rotation.LIMITS,
            "estimate_sources": [source_a, source_b],
        })
    return {"acceptance": "FAIL" if report["failed_gates"] else "PASS", "offset_ns": candidate["offset_ns"],
            "failed_gates": report["failed_gates"]}


def frozen_candidate(path: Path, intrinsics: dict) -> tuple[str, dict]:
    seal = c02_bundle(path, "fit")
    candidate = read_json(path / "frozen.json")
    R_CI = np.asarray(candidate["R_CI"], dtype=np.float64)
    if (candidate["artifact_type"] != ARTIFACT or candidate["schema_version"] != 1
            or candidate["c01_manifest_sha256"] != C01_MANIFEST
            or candidate["camera_signature"] != intrinsics["camera_signature"]
            or candidate["axes"] != AXES or candidate["clocks"] != CLOCKS
            or candidate["thresholds"] != rotation.LIMITS or candidate["search_offsets_ns"] != list(rotation.OFFSETS_NS)
            or type(candidate["offset_ns"]) is not int or candidate["offset_ns"] not in rotation.OFFSETS_NS
            or R_CI.shape != (3, 3) or not np.isfinite(R_CI).all()
            or not np.allclose(R_CI @ R_CI.T, np.eye(3), atol=1e-8, rtol=0)
            or not np.isclose(np.linalg.det(R_CI), 1, atol=1e-8, rtol=0)):
        raise ValueError("Invalid frozen C02 candidate, intrinsics provenance or SO(3) convention")
    return seal, candidate


def validate(target: Path, holdout: Path, frozen_path: Path, intrinsics: dict) -> dict:
    seal, candidate = frozen_candidate(frozen_path, intrinsics)
    motion, source = vision_take(holdout, "holdout", intrinsics, target, seal)
    for estimate in candidate["estimate_sources"]:
        check_independence(estimate, source)
    report = rotation.validate(motion, np.array(candidate["R_CI"]), candidate["offset_ns"])
    write_json(target / "metrics.json", report | {
        "thresholds": rotation.LIMITS, "holdout_source": source, "frozen_c02_manifest_sha256": seal,
    })
    if not report["failed_gates"]:
        write_json(target / "extrinsics.json", candidate | {
            "c02_validation": "PASS", "frozen_c02_manifest_sha256": seal, "holdout_source": source,
        })
    return {"acceptance": "FAIL" if report["failed_gates"] else "PASS", "failed_gates": report["failed_gates"],
            "rotation_rms_deg": report["frozen_residual"]["rotation_rms_deg"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="stage", required=True)
    pre = stages.add_parser("preflight")
    take = stages.add_parser("capture")
    take.add_argument("role", choices=ROLES)
    take.add_argument("--frozen", type=Path)
    fit_parser = stages.add_parser("fit")
    fit_parser.add_argument("--estimate-a", required=True, type=Path)
    fit_parser.add_argument("--estimate-b", required=True, type=Path)
    val = stages.add_parser("validate")
    val.add_argument("--holdout", required=True, type=Path)
    val.add_argument("--frozen", required=True, type=Path)
    for stage in (pre, take, fit_parser, val):
        stage.add_argument("--c01", required=True, type=Path)
        stage.add_argument("--output", required=True, type=Path)
    for stage in (pre, take):
        stage.add_argument("--imu-lib", required=True, type=Path)
    args = parser.parse_args(argv)

    try:
        inputs = [value.resolve() for name, value in vars(args).items() if name != "output" and isinstance(value, Path)]
        if (args.output.exists() or args.output.is_symlink()
                or any(args.output.resolve().is_relative_to(path) for path in inputs)):
            raise day3.Blocked("Choose a fresh C02 output directory outside all inputs")
        intrinsics = accepted_intrinsics(args.c01)
        cv2.setNumThreads(1)
        command = args.stage
        if args.stage in ("preflight", "capture"):
            day3.require_pi()
            if not args.imu_lib.is_file():
                raise day3.Blocked("Build or supply the native libevs_imu.so")
        if args.stage == "preflight":
            day3.require_ready("C02 checkerboard and native IMU preflight", "A few stationary seconds.",
                               "Place the fixed checkerboard in view and keep the rig still.")
            action = lambda target: preflight(target, intrinsics, args.imu_lib)
        elif args.stage == "capture":
            seal = None
            if args.role == "holdout":
                if args.frozen is None:
                    raise day3.Blocked("Seal a passing C02 fit before acquiring the independent holdout")
                seal, frozen = frozen_candidate(args.frozen, intrinsics)
                if day3.digest(args.imu_lib) != frozen["native_imu_sha256"]:
                    raise ValueError("Holdout native IMU binary differs from the frozen fit")
            elif args.frozen is not None:
                raise ValueError("Estimation captures precede the frozen fit")
            day3.require_ready(f"C02 Prototype V1 {args.role}", f"{SECONDS} seconds plus stationary bias and setup.",
                               "Keep the checkerboard fixed and the rig still until the ROLL cue.")
            command = f"capture-{args.role}"
            action = lambda target: capture(target, args.role, intrinsics, args.imu_lib, seal)
        elif args.stage == "fit":
            if args.estimate_a.resolve() == args.estimate_b.resolve():
                raise ValueError("Supply distinct estimation capture bundles")
            action = lambda target: fit(target, args.estimate_a, args.estimate_b, intrinsics)
        else:
            action = lambda target: validate(target, args.holdout, args.frozen, intrinsics)
        return c01.execute(args.output, command, action, protocol=PROTOCOL)
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, cv2.error) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
