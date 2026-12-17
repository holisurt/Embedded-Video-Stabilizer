"""Phase 3C C01 operator-controlled checkerboard acquisition and offline validation."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from sys import maxsize
from threading import Condition, Event, Thread
from typing import Callable
from uuid import uuid4

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource, boottime_ns
from embedded_video_stabilizer.live_roll import FIT_MANIFEST
from embedded_video_stabilizer.recording import profile_git_state, read_json, write_json
from scripts import c01_model as model
from scripts.c01_preview import Preview

PROTOCOL = "phase3c-c01-intrinsics-v1"
BURST_FRAMES = 2 * roll.FPS
MAX_ATTEMPTS = 3
FIT_CUES = (
    "Center, front-on, medium distance",
    "Center, front-on, farther away",
    "Center, front-on, closer, full white border inside frame",
    "Center, rotate the board in its own plane, medium distance",
    "Top left, front-on, bring inner corners near both edges",
    "Top right, front-on, bring inner corners near both edges",
    "Bottom left, front-on, bring inner corners near both edges",
    "Bottom right, front-on, bring inner corners near both edges",
    "Top left, tilt with the right edge closer",
    "Top right, tilt with the left edge closer",
    "Bottom left, tilt with the top edge closer",
    "Bottom right, tilt with the bottom edge closer",
    "Left of center, tilt with the right edge closer",
    "Right of center, tilt with the left edge closer",
    "Above center, tilt with the top edge closer",
    "Below center, tilt with the bottom edge closer",
    "Center, left and top edges closer, rotate slightly in plane",
    "Center, right and bottom edges closer, rotate slightly in plane",
    "Left half, front-on and closer than the medium view",
    "Right half, front-on and farther than the medium view",
)
HOLDOUT_CUES = (
    "New top-left placement, right and top edges closer, reach toward both image edges",
    "New top-right placement, left and top edges closer, reach toward both image edges",
    "New bottom-left placement, right and bottom edges closer, reach toward both image edges",
    "New bottom-right placement, left and bottom edges closer, reach toward both image edges",
    "New center placement, front-on and close",
    "New left-half placement, farther away and rotated in plane",
    "New right-half placement, closer with a moderate diagonal tilt",
    "New center placement, medium distance with a different diagonal tilt",
)
IDENTITY_TRANSFORM = {"hflip": 0, "vflip": 0, "transpose": 0}


def approved_signature(proof: Path, *, manifest_name: str = "SHA256SUMS") -> dict:
    manifest = proof / manifest_name
    if day3.digest(manifest) != FIT_MANIFEST:
        raise day3.Blocked("Use the pinned accepted Prototype V1 fit directory")
    fit_file = proof / "fit.json"
    if f"{day3.digest(fit_file)}  fit.json" not in manifest.read_text(encoding="utf-8").splitlines():
        raise ValueError("Accepted fit payload does not match its pinned seal")
    signature = read_json(fit_file)["camera_signature"]
    if (signature["size"] != list(roll.SIZE) or signature["rotation"] != 0
            or signature["main"]["format"] != "XRGB8888" or not signature["sensor"] or not signature["scaler_crop"]):
        raise ValueError("Accepted signature is incompatible with C01 540p30 geometry")
    return signature


def verify_signature(configuration: dict, crop: str, expected: dict) -> None:
    actual = roll.stream_signature(configuration["rotation_deg"], configuration, crop)
    if (actual != expected or configuration["active_transform"] != IDENTITY_TRANSFORM
            or configuration["requested_fps"] != roll.FPS or configuration["pixel_byte_order"] != "BGRX"):
        raise ValueError(f"Camera signature differs from the accepted Prototype V1 signature: {actual}")


@dataclass(frozen=True)
class Shot:
    trigger_ns: int
    first: CameraFrame
    last: CameraFrame


class LiveShots:
    """Drain one bounded CameraSource while the operator positions each pose."""

    def __init__(self, camera: CameraSource, signature: dict, preview: Preview | None):
        self.camera, self.signature, self.preview = camera, signature, preview
        self.condition = Condition()
        self.stop = Event()
        self.error: Exception | None = None
        self.trigger_ns: int | None = None
        self.first: CameraFrame | None = None
        self.result: Shot | None = None

    def __enter__(self):
        verify_signature(self.camera.configuration, self.signature["scaler_crop"], self.signature)
        self.worker = Thread(target=self.drain, name="c01-camera-drain")
        self.worker.start()
        return self

    def __exit__(self, exc_type, *_exc):
        self.stop.set()
        self.worker.join()
        if exc_type is None:
            with self.condition:
                self.check()

    def check(self) -> None:
        if self.error is not None:
            raise RuntimeError(f"C01 live camera failed: {self.error}") from self.error
        if self.camera.dropped or self.camera.error is not None:
            raise RuntimeError("C01 camera queue dropped frames or the producer failed") from self.camera.error

    def drain(self) -> None:
        previous = None
        try:
            for frame in self.camera.frames():
                if self.stop.is_set():
                    return
                if str(frame.scaler_crop) != self.signature["scaler_crop"]:
                    raise ValueError("Per-frame ScalerCrop differs from the accepted Prototype V1 signature")
                roll.validate_camera_frame(frame, 0 if previous is None else previous.frame_id + 1, previous)
                previous = frame
                with self.condition:
                    self.check()
                    if self.trigger_ns is not None and frame.sensor_timestamp_ns > self.trigger_ns:
                        if self.first is None:
                            self.first = frame
                        if frame.frame_id - self.first.frame_id == BURST_FRAMES - 1:
                            self.result = Shot(self.trigger_ns, self.first, frame)
                            self.trigger_ns = None
                            self.condition.notify()
                if self.preview is not None:
                    self.preview.publish(frame)
            raise RuntimeError("C01 live camera ended unexpectedly")
        except Exception as error:
            with self.condition:
                if not self.stop.is_set():
                    self.error = error
                    self.condition.notify_all()

    def shot(self) -> Shot:
        with self.condition:
            self.check()
            self.trigger_ns = boottime_ns()
            self.first = self.result = None
            try:
                ready = self.condition.wait_for(lambda: self.result is not None or self.error is not None, timeout=5)
                self.check()
                if not ready or self.result is None:
                    raise TimeoutError("C01 timed out waiting for 60 post-SHOT camera frames")
                return self.result
            finally:
                self.trigger_ns = None


def collect(target: Path, role: str, signature: dict, board: dict, proof: Path,
            frozen_manifest: str | None, *, preview_port: int | None = None,
            camera_factory=CameraSource) -> dict:
    cues = FIT_CUES if role == "fit" else HOLDOUT_CUES
    (target / "images").mkdir()
    reference = target / "camera-reference"
    reference.mkdir()
    (reference / "fit.json").write_bytes((proof / "fit.json").read_bytes())
    # A distinct filename lets the outer manifest cover this nested reference seal.
    (reference / "fit-manifest.txt").write_bytes((proof / "SHA256SUMS").read_bytes())
    records = []
    session = {"role": role, "session_id": uuid4().hex, "board": board, "camera_signature": signature,
               "accepted_camera_fit_manifest_sha256": FIT_MANIFEST, "frozen_manifest_sha256": frozen_manifest,
               "requested_fps": roll.FPS, "burst_frames": BURST_FRAMES, "shot_schema": 2,
               "preview_port": preview_port,
               "sensor_clock": "libcamera SensorTimestamp (CLOCK_BOOTTIME ns)",
               "observation_clock": "CLOCK_BOOTTIME ns at Picamera2 post_callback entry", "attempts": records}
    try:
        with ExitStack() as stack:
            preview = stack.enter_context(Preview(preview_port)) if preview_port is not None else None
            camera = stack.enter_context(camera_factory(
                roll.SIZE, fps=roll.FPS, capacity=24, rotate_180=False, verify_transform=True,
                observe=lambda *_args: None, limit_frames=maxsize,
            ))
            live = stack.enter_context(LiveShots(camera, signature, preview))
            if preview is not None:
                print(f"C01 preview listening on Pi 127.0.0.1:{preview_port}", flush=True)
            for slot, cue in enumerate(cues, start=1):
                print(f"POSE {slot:02d}/{len(cues)} {cue}. Keep the entire checkerboard and white margin in frame.",
                      flush=True)
                if preview is not None:
                    preview.set_cue(f"POSE {slot:02d}/{len(cues)}  {cue}")
                for attempt in range(1, MAX_ATTEMPTS + 1):
                    day3.require_local_confirmation("SHOT")
                    shot = live.shot()
                    frame = shot.last
                    image = frame.pixels[:, :, :3]
                    relative = f"images/{slot:02d}-{attempt}.png"
                    if not cv2.imwrite(str(target / relative), image):
                        raise OSError(f"Failed to save original camera image {relative}")
                    record = {
                        "slot": slot, "attempt": attempt, "cue": cue, "image": relative, "selected": False,
                        "camera_configuration": camera.configuration, "scaler_crop": str(frame.scaler_crop),
                        "frame_id": BURST_FRAMES-1, "burst_frame_index": BURST_FRAMES-1,
                        "source_frame_id": frame.frame_id, "first_source_frame_id": shot.first.frame_id,
                        "first_sequence": shot.first.camera_sequence, "first_sensor_ns": shot.first.sensor_timestamp_ns,
                        "shot_boottime_ns": shot.trigger_ns, "sequence": frame.camera_sequence,
                        "sensor_ns": frame.sensor_timestamp_ns, "observed_ns": frame.host_observation_ns,
                        "exposure_us": frame.exposure_us,
                    }
                    records.append(record)
                    if model.detect(image) is not None:
                        record["selected"] = True
                        print(f"PASS checkerboard detection {relative}", flush=True)
                        break
                    print(f"FAIL checkerboard detection {relative}. Improve lighting, focus or framing and retry.",
                          flush=True)
                else:
                    raise ValueError(f"Checkerboard detection failed on all attempts for pose {slot}")
    finally:
        write_json(target / "capture.json", session)
    return {"acceptance": "PASS", "selected_views": len(cues), "attempts": len(records)}


def checked_bundle(path: Path, command: str) -> str:
    manifest = path / "SHA256SUMS"
    if not manifest.is_file():
        raise day3.Blocked(f"Missing sealed C01 {command} evidence at {path}")
    if any(item.is_symlink() for item in path.rglob("*")):
        raise ValueError("C01 bundles require local regular payloads")
    if manifest.read_text(encoding="utf-8") != day3.evidence_manifest(path):
        raise ValueError(f"C01 SHA-256 mismatch at {path}")
    run = read_json(path / "experiment.json")
    if (run["protocol"] != PROTOCOL or run["command"] != command
            or read_json(path / "outcome.json")["acceptance"] != "PASS"):
        raise day3.Blocked(f"A PASS C01 {command} bundle is required at {path}")
    return day3.digest(manifest)


def load_capture(path: Path, role: str) -> tuple[dict, str, list[model.View], list[str]]:
    seal = checked_bundle(path, f"capture-{role}")
    info = read_json(path / "capture.json")
    signature = approved_signature(path / "camera-reference", manifest_name="fit-manifest.txt")
    cues = FIT_CUES if role == "fit" else HOLDOUT_CUES
    if (info["role"] != role or info["camera_signature"] != signature
            or info["accepted_camera_fit_manifest_sha256"] != FIT_MANIFEST
            or info["requested_fps"] != roll.FPS or info["burst_frames"] != BURST_FRAMES):
        raise ValueError("C01 capture metadata or camera signature is inconsistent")
    board = info["board"]
    if board != board_record(board["id"], board["square_mm"]):
        raise ValueError("C01 checkerboard metadata is inconsistent")
    views, hashes = [], []
    slot, attempt = 1, 1
    last_ns = last_source_id = -1
    schema = info.get("shot_schema", 1)
    if schema not in (1, 2):
        raise ValueError("Unsupported C01 shot schema")
    for row in info["attempts"]:
        verify_signature(row["camera_configuration"], row["scaler_crop"], signature)
        name = f"images/{slot:02d}-{attempt}.png"
        if (slot > len(cues) or attempt > MAX_ATTEMPTS or row["slot"] != slot or row["attempt"] != attempt
                or row["image"] != name or row["cue"] != cues[slot-1] or not (path / name).is_file()
                or type(row["selected"]) is not bool
                or row["frame_id"] != BURST_FRAMES-1 or row["sequence"] is None
                or not last_ns < row["sensor_ns"] <= row["observed_ns"] or row["exposure_us"] <= 0):
            raise ValueError("C01 image capture lineage is inconsistent")
        if schema == 2:
            if (row["burst_frame_index"] != BURST_FRAMES-1
                    or row["first_source_frame_id"] <= last_source_id
                    or row["source_frame_id"] - row["first_source_frame_id"] != BURST_FRAMES-1
                    or row["sequence"] - row["first_sequence"] != BURST_FRAMES-1
                    or not last_ns < row["shot_boottime_ns"] < row["first_sensor_ns"] < row["sensor_ns"]):
                raise ValueError("C01 post-SHOT burst lineage is inconsistent")
            last_source_id = row["source_frame_id"]
        last_ns = row["sensor_ns"]
        if row["selected"]:
            image = cv2.imread(str(path / name), cv2.IMREAD_UNCHANGED)
            if image is None or (corners := model.detect(image)) is None:
                raise ValueError(f"Unable to redetect corners in original selected image {name}")
            views.append(model.View(name, corners))
            hashes.append(day3.digest(path / name))
            slot, attempt = slot + 1, 1
        else:
            attempt += 1
    if len(views) != len(cues) or len(set(hashes)) != len(hashes):
        raise ValueError("Selected C01 images are incomplete or contain exact duplicates")
    return info, seal, views, hashes


def board_record(board_id: str, square_mm: float) -> dict:
    model.board_points(square_mm)
    if not board_id.strip():
        raise ValueError("Give the physical checkerboard a stable nonempty ID")
    return {"id": board_id, "inner_corners_cols_rows": list(model.PATTERN), "square_mm": square_mm}


def fit_intrinsics(target: Path, capture: Path) -> dict:
    info, seal, views, hashes = load_capture(capture, "fit")
    intrinsics, report = model.fit(views, info["board"]["square_mm"])
    write_json(target / "fit-corners.json", {"views": [
        {"image": view.image, "sha256": digest, "corners_px": view.corners.tolist()}
        for view, digest in zip(views, hashes, strict=True)
    ]})
    write_json(target / "intrinsics-candidate.json", intrinsics | {
        "artifact_type": "C01_INTRINSICS_ONLY", "schema_version": 1, "lens_model": "opencv_pinhole_k1_k2_p1_p2_k3",
        "image_size": list(roll.SIZE), "camera_signature": info["camera_signature"], "board": info["board"],
        "capture_session_id": info["session_id"], "fit_capture_manifest_sha256": seal,
        "accepted_camera_fit_manifest_sha256": FIT_MANIFEST,
    })
    write_json(target / "metrics.json", report | {"thresholds": model.LIMITS})
    return outcome(report)


def outcome(report: dict) -> dict:
    return {"acceptance": "FAIL" if report["failed_gates"] else "PASS",
            "failed_gates": report["failed_gates"], "rms_px": report["rms_px"]}


def frozen_model(path: Path) -> tuple[str, dict]:
    seal = checked_bundle(path, "fit")
    frozen = read_json(path / "intrinsics-candidate.json")
    if (frozen["artifact_type"] != "C01_INTRINSICS_ONLY" or frozen["image_size"] != list(roll.SIZE)
            or frozen["schema_version"] != 1 or frozen["lens_model"] != "opencv_pinhole_k1_k2_p1_p2_k3"
            or frozen["accepted_camera_fit_manifest_sha256"] != FIT_MANIFEST
            or model.model_gates(np.asarray(frozen["K"], dtype=np.float64), np.asarray(frozen["D"], dtype=np.float64))):
        raise ValueError("Invalid frozen C01 model")
    return seal, frozen


def validate_intrinsics(target: Path, capture: Path, fit_path: Path) -> dict:
    fit_seal, frozen = frozen_model(fit_path)
    info, holdout_seal, views, hashes = load_capture(capture, "holdout")
    if (info["frozen_manifest_sha256"] != fit_seal or info["session_id"] == frozen["capture_session_id"]
            or info["board"] != frozen["board"] or info["camera_signature"] != frozen["camera_signature"]):
        raise ValueError("Holdout must use a fresh capture and exactly the frozen fit, target and camera signature")
    corners = read_json(fit_path / "fit-corners.json")["views"]
    if set(hashes) & {row["sha256"] for row in corners}:
        raise ValueError("Holdout reuses fit image data")
    references = [model.View(row["image"], np.asarray(row["corners_px"], dtype=np.float32)) for row in corners]
    report = model.validate(views, references, info["board"]["square_mm"], frozen)
    report.update(thresholds=model.LIMITS, frozen_manifest_sha256=fit_seal,
                  holdout_capture_manifest_sha256=holdout_seal, holdout_session_id=info["session_id"])
    write_json(target / "metrics.json", report)
    write_json(target / "holdout-corners.json", {"views": [
        {"image": view.image, "sha256": digest, "corners_px": view.corners.tolist()}
        for view, digest in zip(views, hashes, strict=True)
    ]})
    if not report["failed_gates"]:
        write_json(target / "intrinsics.json", frozen | {
            "frozen_manifest_sha256": fit_seal, "holdout_capture_manifest_sha256": holdout_seal,
            "c01_intrinsics_validation": "PASS",
        })
    return outcome(report)


def execute(target: Path, command: str, action: Callable[[Path], dict]) -> int:
    target.mkdir(parents=True, exist_ok=False)
    write_json(target / "experiment.json", {
        "protocol": PROTOCOL, "command": command, "git": profile_git_state(),
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "opencv_version": cv2.__version__, "numpy_version": np.__version__,
    })
    try:
        summary = action(target)
    except (day3.Blocked, FileNotFoundError, ModuleNotFoundError, PermissionError) as error:
        summary = {"acceptance": "BLOCKED", "reason": day3.error_description(error)}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, cv2.error, KeyboardInterrupt) as error:
        summary = {"acceptance": "FAIL", "reason": day3.error_description(error)}
    write_json(target / "outcome.json", summary)
    (target / "SHA256SUMS").write_text(day3.evidence_manifest(target), encoding="utf-8")
    print(summary, target, flush=True)
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[summary["acceptance"]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    stages = parser.add_subparsers(dest="stage", required=True)
    capture = stages.add_parser("capture")
    capture.add_argument("role", choices=("fit", "holdout"))
    capture.add_argument("--accepted-fit", required=True, type=Path)
    capture.add_argument("--board-id", required=True)
    capture.add_argument("--square-mm", required=True, type=float)
    capture.add_argument("--frozen", type=Path)
    capture.add_argument("--preview-port", type=int, help="Enable MJPEG on this Pi loopback port")
    fit = stages.add_parser("fit")
    fit.add_argument("--capture", required=True, type=Path)
    validation = stages.add_parser("validate")
    validation.add_argument("--capture", required=True, type=Path)
    validation.add_argument("--frozen", required=True, type=Path)
    for stage in (capture, fit, validation):
        stage.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        sources = [value for name in ("accepted_fit", "capture", "frozen")
                   if (value := getattr(args, name, None)) is not None]
        if (args.output.exists() or args.output.is_symlink()
                or any(args.output.resolve().is_relative_to(source.resolve()) for source in sources)):
            raise day3.Blocked("Choose a fresh C01 directory outside every input bundle")
        cv2.setNumThreads(1)
        if args.stage == "capture":
            if args.preview_port is not None and not 1024 <= args.preview_port <= 65535:
                raise ValueError("Choose a preview port from 1024 through 65535")
            day3.require_pi()
            if day3.checked_evidence(args.accepted_fit, "fit") != FIT_MANIFEST:
                raise day3.Blocked("Use the pinned accepted Prototype V1 fit")
            signature = approved_signature(args.accepted_fit)
            board = board_record(args.board_id, args.square_mm)
            seal = None
            if args.role == "holdout":
                if args.frozen is None:
                    raise day3.Blocked("Freeze a passing fit before capturing holdout views")
                seal, frozen = frozen_model(args.frozen)
                if frozen["board"] != board or frozen["camera_signature"] != signature:
                    raise ValueError("Holdout board and camera signature must match the frozen fit")
            elif args.frozen is not None:
                raise ValueError("The fit capture takes no prior intrinsics")
            day3.require_ready(f"C01 Prototype V1 {args.role} checkerboard capture",
                               "Two seconds per shot, plus operator positioning.",
                               "Keep the 0-degree mount and lens fixed. Move the flat checkerboard between shots.")
            return execute(args.output, f"capture-{args.role}",
                           lambda target: collect(target, args.role, signature, board, args.accepted_fit, seal,
                                                  preview_port=args.preview_port))
        if args.stage == "fit":
            return execute(args.output, "fit", lambda target: fit_intrinsics(target, args.capture))
        return execute(args.output, "validate", lambda target: validate_intrinsics(target, args.capture, args.frozen))
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, cv2.error) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
