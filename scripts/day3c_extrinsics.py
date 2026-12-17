"""C02 headless native gyro XYZ and checkerboard rotational calibration."""

import argparse
from itertools import islice
from pathlib import Path
from threading import Event

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame
from embedded_video_stabilizer.imu.live_capture import logged_imu, stationary_window, validate_stationary_window
from embedded_video_stabilizer.recording import decode_video, read_json, rows, write_json
from scripts import c01_model, c02_rotation as rotation, c02_shutter, day3c_intrinsics as c01

PROTOCOL = "phase3c-c02-rotational-calibration-v1"
C01_MANIFEST = "08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f"
C01_CHECKPOINT = "3f39238985fd0b874f7748d3ba271b93d9129116"
C01_PI_REVISION = "d7b9d13a1ae0c6de58f3dfb00b02e2bd7540c49b"
SHUTTER_TRIAL = {
    "manifest_sha256": "06968142f5c529481fe4592f018edcb73c041a0c5c520a409066b8c6649eaf70",
    "pi_revision": "f4674e8b4c8db42c56cea3e50ae1c36bb0ed2ae8",
}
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


def exposure_profile(exposure_us: int | None) -> dict:
    return {"mode": "auto" if exposure_us is None else "fixed",
            "requested_exposure_us": exposure_us, "analogue_gain_mode": "auto"}


def recorded_exposure_profile(metadata: dict) -> dict:
    profile = metadata.get("exposure_profile", exposure_profile(None))
    if profile == exposure_profile(None):
        return profile
    if profile == exposure_profile(c02_shutter.FIXED_EXPOSURE_US) and metadata.get("shutter_trial") == SHUTTER_TRIAL:
        return profile
    raise ValueError("Unsupported C02 exposure profile or missing fixed-9ms shutter provenance")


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
    provenance = data["day3"]
    profile = recorded_exposure_profile(provenance)
    frame_rows = list(rows(take.path / "frames.csv"))
    exposure = [int(row["exposure_us"]) for row in frame_rows]
    exposure_range = [min(exposure), max(exposure)]
    if profile["mode"] == "fixed" and not c02_shutter.fixed_exposure_in_range(*exposure_range):
        raise ValueError(f"Fixed-9ms exposure outside 8000–10000 us: measured range {exposure_range} us")
    analogue_gains, digital_gains = [], []
    if "exposure_profile" in provenance:
        for row in frame_rows:
            analogue = float(row["analogue_gain"]) if row.get("analogue_gain") else None
            digital = float(row["digital_gain"]) if row.get("digital_gain") else None
            c02_shutter.validate_gain_metadata(int(row["frame_id"]), analogue, digital)
            analogue_gains.append(analogue)
            if digital is not None:
                digital_gains.append(digital)
    return {"frames": len(take.frame_times), "fps": fps, "camera_max_interval_ns": int(max(np.diff(take.frame_times))),
            "imu_mean_hz": imu_hz, "imu_max_interval_ns": int(np.diff(times[left:right+1]).max()),
            "exposure_profile": profile, "exposure_us_range": exposure_range,
            "analogue_gain_range": [min(analogue_gains), max(analogue_gains)] if analogue_gains else None,
            "digital_gain_range": [min(digital_gains), max(digital_gains)] if digital_gains else None,
            "camera_queue_dropped": 0,
            "imu_queue_dropped": 0, "preview": "disabled"}


def capture(target: Path, role: str, intrinsics: dict, library: Path, frozen_seal: str | None,
            exposure_us: int | None = None) -> dict:
    provenance = {"c01_manifest_sha256": C01_MANIFEST, "native_imu_sha256": day3.digest(library),
                  "frozen_c02_manifest_sha256": frozen_seal, "clocks": CLOCKS, "axes": AXES,
                  "exposure_profile": exposure_profile(exposure_us)}
    if exposure_us is not None:
        provenance["shutter_trial"] = SHUTTER_TRIAL
    before = {frame_s * roll.FPS: cue for frame_s, cue in CUES.items()}
    signature = intrinsics["camera_signature"]
    roll.capture_into(target, role, 0, native_library=library, capture_label=PROTOCOL, expected_camera=signature,
                      provenance=provenance, seconds=SECONDS, cues=before, fixed_exposure_us=exposure_us,
                      record_camera_gain=True)
    if day3.digest(library) != provenance["native_imu_sha256"]:
        raise ValueError("Native IMU binary changed during acquisition")
    summary = inspect_take(roll.read_take(target, role, capture_label=PROTOCOL, seconds=SECONDS), signature)
    return {"acceptance": "PASS", **summary}


def write_continuity_evidence(target: Path, take: roll.Take, role: str, seal: str,
                              error: rotation.PoseContinuityError) -> None:
    first = error.frames[0]["frame_id"]
    failed = error.frames[-1]["frame_id"]
    end = min(len(take.frame_times), failed + 4)
    cues = [row for row in rows(take.path / "cues.csv") if row["frame_id"]]
    source_frames = list(rows(take.path / "frames.csv"))
    observations = {row["frame_id"]: row.copy() for row in error.frames}

    def annotate_metadata(observation: dict) -> None:
        frame_id = observation["frame_id"]
        cue = next((row for row in reversed(cues) if int(row["frame_id"]) <= frame_id), None)
        observation.update(cue=cue["cue"] if cue else None, cue_frame_id=int(cue["frame_id"]) if cue else None,
                           cue_terminal_boottime_ns=int(cue["terminal_boottime_ns"]) if cue else None,
                           elapsed_ns=observation["sensor_ns"] - take.frame_times[0],
                           exposure_us=int(source_frames[frame_id]["exposure_us"]))

    for observation in observations.values():
        annotate_metadata(observation)
        observation["tracking_evaluated"] = True
    last_valid = error.last_valid.copy() if error.last_valid else None
    if last_valid is not None:
        annotate_metadata(last_valid)
    report = {
        "take": role, "capture_manifest_sha256": seal, "video": "raw.mp4",
        "sensor_clock": CLOCKS["camera"], "failure": observations[failed], "last_valid": last_valid,
        "thresholds": {name: rotation.LIMITS[name] for name in (
            "max_missing_pose_frames", "max_pose_reprojection_rms_px", "pose_candidate_margin_px",
            "max_rotation_step_deg", "max_translation_step_depth_fraction",
        )},
        "detection_note": "Zero means no complete SB detection. Partial corner counts and margins are unavailable.",
        "frames": list(observations.values()),
    }
    report_path = target / f"{role}-continuity.json"
    write_json(report_path, report)

    tiles = []
    with_video = decode_video(take.path / "raw.mp4", roll.FPS, roll.SIZE)
    try:
        for frame_id, frame in enumerate(islice(with_video, first, end), start=first):
            if frame_id not in observations:
                height, width = frame.shape[:2]
                observation = {"frame_id": frame_id, "sensor_ns": take.frame_times[frame_id],
                               "tracking_evaluated": False,
                               **rotation.corner_observation(c01_model.detect(frame), width, height)}
                annotate_metadata(observation)
                observations[frame_id] = observation
            row = observations[frame_id]
            tile = cv2.resize(frame, (480, 270), interpolation=cv2.INTER_AREA)
            for x, y in row["corners_px"]:
                cv2.circle(tile, (round(x / 2), round(y / 2)), 2, (40, 255, 40), -1)
            label = f"{role} {frame_id:04d}  {row['cue']}  {row['detected_corner_count']}/54"
            if frame_id == failed:
                label += "  FAIL"
            if not row["tracking_evaluated"]:
                label += "  context"
            banner = np.full((28, 480, 3), (45, 45, 160) if frame_id == failed else (28, 28, 28), dtype=np.uint8)
            cv2.putText(banner, label, (8, 19), cv2.FONT_HERSHEY_SIMPLEX, .49, (255, 255, 255), 1, cv2.LINE_AA)
            tiles.append(np.vstack((banner, tile)))
    finally:
        with_video.close()
    if len(tiles) != end - first:
        raise ValueError("Could not decode all continuity context frames")
    tiles.extend(np.zeros_like(tiles[0]) for _ in range(-len(tiles) % 3))
    montage = np.vstack([np.hstack(tiles[i:i+3]) for i in range(0, len(tiles), 3)])
    png = target / f"{role}-continuity.png"
    if not cv2.imwrite(str(png), montage):
        raise OSError("Could not write the C02 continuity montage")
    write_json(report_path, report | {"frames": list(observations.values()), "montage": png.name})


def sealed_take(path: Path, role: str, frozen_seal: str | None = None) -> tuple[roll.Take, str]:
    seal = c02_bundle(path, f"capture-{role}")
    take = roll.read_take(path, role, capture_label=PROTOCOL, seconds=SECONDS)
    info = take.metadata["day3"]
    if (info["c01_manifest_sha256"] != C01_MANIFEST or info["frozen_c02_manifest_sha256"] != frozen_seal
            or info["clocks"] != CLOCKS or info["axes"] != AXES):
        raise ValueError("C02 capture is bound to different intrinsics, clocks, axes or frozen C02 parameters")
    return take, seal


def vision_take(take: roll.Take, seal: str, intrinsics: dict, target: Path) -> tuple[rotation.Prepared, dict]:
    path = take.path
    role, info = take.metadata["purpose"], take.metadata["day3"]
    acquisition = inspect_take(take, intrinsics["camera_signature"])
    video = path / "raw.mp4"
    try:
        motion, tracking = rotation.track(decode_video(video, roll.FPS, roll.SIZE), take.frame_times, intrinsics)
    except rotation.PoseContinuityError as error:
        try:
            write_continuity_evidence(target, take, role, seal, error)
        except (OSError, RuntimeError, ValueError, KeyError, cv2.error) as diagnostic_error:
            write_json(target / f"{role}-continuity-evidence-error.json",
                       {"take": role, "reason": day3.error_description(diagnostic_error)})
        raise
    write_json(target / f"{role}-poses.json", tracking)
    source = {
        "capture_manifest_sha256": seal, "session_id": take.metadata["session"], "video_sha256": day3.digest(video),
        "imu_sha256": day3.digest(path / "imu.csv"), "native_imu_sha256": info["native_imu_sha256"],
        "acquisition": acquisition, "exposure_profile": acquisition["exposure_profile"],
    }
    if source["exposure_profile"]["mode"] == "fixed":
        source["shutter_trial"] = info["shutter_trial"]
    return rotation.prepare(motion, np.asarray(take.imu_times, dtype=np.int64), take.rates - take.bias), source


def check_independence(a: dict, b: dict) -> None:
    if (any(a[key] == b[key] for key in ("capture_manifest_sha256", "session_id", "video_sha256", "imu_sha256"))
            or a["native_imu_sha256"] != b["native_imu_sha256"]):
        raise ValueError("C02 requires independent motion captures with a matching native IMU binary")


def fit(target: Path, a: Path, b: Path, intrinsics: dict, *, diagnose_continuity: bool = False) -> dict:
    take_a, seal_a = sealed_take(a, "estimate-a")
    take_b, seal_b = sealed_take(b, "estimate-b")
    profile_a = recorded_exposure_profile(take_a.metadata["day3"])
    profile_b = recorded_exposure_profile(take_b.metadata["day3"])
    if diagnose_continuity:
        write_json(target / "replay-inputs.json", {
            "c01_manifest_sha256": C01_MANIFEST, "estimate_a_manifest_sha256": seal_a,
            "estimate_b_manifest_sha256": seal_b, "estimate_a_exposure_profile": profile_a,
            "estimate_b_exposure_profile": profile_b,
        })
    if profile_a != profile_b:
        raise ValueError(f"C02 estimate A/B exposure profiles differ: A {profile_a}, B {profile_b}")
    try:
        motion_a, source_a = vision_take(take_a, seal_a, intrinsics, target)
    except rotation.PoseContinuityError:
        if diagnose_continuity:
            try:
                _, source_b = vision_take(take_b, seal_b, intrinsics, target)
                status = {"acceptance": "PASS", "source": source_b}
            except (day3.Blocked, OSError, RuntimeError, ValueError, KeyError, TypeError, cv2.error) as error:
                status = {"acceptance": "FAIL", "reason": day3.error_description(error)}
            write_json(target / "estimate-b-replay.json", status)
        raise
    motion_b, source_b = vision_take(take_b, seal_b, intrinsics, target)
    check_independence(source_a, source_b)
    candidate, report = rotation.fit((motion_a, motion_b))
    exposure = {"exposure_profile": profile_a}
    if profile_a["mode"] == "fixed":
        exposure["shutter_trial"] = source_a["shutter_trial"]
    write_json(target / "metrics.json", report | {"thresholds": rotation.LIMITS} | exposure)
    if not report["failed_gates"]:
        write_json(target / "frozen.json", candidate | {
            "artifact_type": ARTIFACT, "schema_version": 1, "clocks": CLOCKS, "axes": AXES,
            "c01_manifest_sha256": C01_MANIFEST, "c01_checkpoint": C01_CHECKPOINT, "c01_pi_revision": C01_PI_REVISION,
            "camera_signature": intrinsics["camera_signature"], "native_imu_sha256": source_a["native_imu_sha256"],
            "search_offsets_ns": list(rotation.OFFSETS_NS), "thresholds": rotation.LIMITS,
            "estimate_sources": [source_a, source_b],
        } | exposure)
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
    profile = recorded_exposure_profile(candidate)
    if any(recorded_exposure_profile(source) != profile for source in candidate["estimate_sources"]):
        raise ValueError("Frozen C02 exposure profile differs from its estimates")
    return seal, candidate | {"exposure_profile": profile}


def validate(target: Path, holdout: Path, frozen_path: Path, intrinsics: dict) -> dict:
    seal, candidate = frozen_candidate(frozen_path, intrinsics)
    take, capture_seal = sealed_take(holdout, "holdout", seal)
    if recorded_exposure_profile(take.metadata["day3"]) != candidate["exposure_profile"]:
        raise ValueError("Holdout capture exposure profile differs from the frozen C02 fit")
    motion, source = vision_take(take, capture_seal, intrinsics, target)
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
    shutter = stages.add_parser("shutter-test", help="Compare auto exposure and 9 ms on short matched PITCH/YAW takes")
    take = stages.add_parser("capture")
    take.add_argument("role", choices=ROLES)
    take.add_argument("--exposure-us", type=int, choices=(c02_shutter.FIXED_EXPOSURE_US,),
                      help="Use fixed 9000 us with automatic gain. Omit for auto exposure.")
    take.add_argument("--frozen", type=Path)
    fit_parser = stages.add_parser("fit")
    fit_parser.add_argument("--estimate-a", required=True, type=Path)
    fit_parser.add_argument("--estimate-b", required=True, type=Path)
    fit_parser.add_argument("--diagnose-continuity", action="store_true",
                            help="Record both seals and inspect estimate B even after a continuity failure in A")
    val = stages.add_parser("validate")
    val.add_argument("--holdout", required=True, type=Path)
    val.add_argument("--frozen", required=True, type=Path)
    for stage in (pre, shutter, take, fit_parser, val):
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
        if args.stage == "shutter-test" and any((parent / "SHA256SUMS").is_file()
                                                for parent in args.output.resolve().parents):
            raise day3.Blocked("Choose a shutter test output outside sealed evidence")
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
        elif args.stage == "shutter-test":
            day3.require_pi()
            action = lambda target: c02_shutter.compare(target, intrinsics, C01_MANIFEST)
        elif args.stage == "capture":
            seal = None
            if args.role == "holdout":
                if args.frozen is None:
                    raise day3.Blocked("Seal a passing C02 fit before acquiring the independent holdout")
                seal, frozen = frozen_candidate(args.frozen, intrinsics)
                if exposure_profile(args.exposure_us) != frozen["exposure_profile"]:
                    raise ValueError("Holdout exposure profile must match the frozen C02 fit "
                                     "(use --exposure-us 9000 for a fixed-9ms fit)")
                if day3.digest(args.imu_lib) != frozen["native_imu_sha256"]:
                    raise ValueError("Holdout native IMU binary differs from the frozen fit")
            elif args.frozen is not None:
                raise ValueError("Estimation captures precede the frozen fit")
            day3.require_ready(f"C02 Prototype V1 {args.role}", f"{SECONDS} seconds plus stationary bias and setup.",
                               "Keep the checkerboard fixed and the rig still until the ROLL cue.")
            command = f"capture-{args.role}"
            action = lambda target: capture(target, args.role, intrinsics, args.imu_lib, seal, args.exposure_us)
        elif args.stage == "fit":
            if args.estimate_a.resolve() == args.estimate_b.resolve():
                raise ValueError("Supply distinct estimation capture bundles")
            action = lambda target: fit(target, args.estimate_a, args.estimate_b, intrinsics,
                                        diagnose_continuity=args.diagnose_continuity)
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
