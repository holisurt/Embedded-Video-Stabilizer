"""Matched camera-only shutter trial for the C02 checkerboard workload."""

from math import isfinite
from pathlib import Path
from statistics import median

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.recording import decode_video, rows, write_json, write_rows
from scripts import c01_model, day3c_intrinsics as c01

FIXED_EXPOSURE_US = 9000
TRIAL_RANGE_US = (8000, 10000)
PHASES = {0: "SETTLE_STILL", 2: "PITCH", 6: "YAW", 10: "STOP_MOTION"}
MOTION_PHASES = ("PITCH", "YAW")
FRAME_COUNT = 11 * roll.FPS
HEADER = (*roll.CAM_HEADER, "phase", *roll.CAM_GAIN_HEADER)


def fixed_exposure_in_range(min_us: int, max_us: int) -> bool:
    return TRIAL_RANGE_US[0] <= min_us <= max_us <= TRIAL_RANGE_US[1]


def validate_gain_metadata(frame_id: int, analogue_gain: float | None, digital_gain: float | None) -> None:
    if analogue_gain is None or not isfinite(analogue_gain) or analogue_gain <= 0:
        raise ValueError(f"Missing or invalid AnalogueGain metadata at frame {frame_id}")
    if digital_gain is not None and (not isfinite(digital_gain) or digital_gain <= 0):
        raise ValueError(f"Invalid DigitalGain metadata at frame {frame_id}")


def capture_arm(target: Path, signature: dict, exposure_us: int | None) -> dict:
    target.mkdir()
    ledger = []
    phase = ""
    cues = {seconds * roll.FPS: name for seconds, name in PHASES.items()}
    previous: CameraFrame | None = None
    camera_options = {"fixed_exposure_us": exposure_us} if exposure_us is not None else {}
    video = target / "raw.mp4"
    try:
        bitrate = roll.roll_config()["encode"]["bitrate_bps"]
        with HardwareEncoder(video, roll.SIZE, fps=roll.FPS, bitrate=bitrate) as encoder:
            with CameraSource(roll.SIZE, fps=roll.FPS, capacity=24, rotate_180=False, verify_transform=True,
                              observe=lambda *_: None, limit_frames=FRAME_COUNT, **camera_options) as camera:
                for frame in camera.frames():
                    roll.validate_camera_frame(frame, len(ledger), previous)
                    if previous is None:
                        c01.verify_signature(camera.configuration, str(frame.scaler_crop), signature)
                    if frame.frame_id in cues:
                        phase = cues[frame.frame_id]
                        print(f"CUE {phase}", flush=True)
                    ledger.append((*roll.camera_observation_row(frame, "queued"), phase,
                                   frame.analogue_gain, frame.digital_gain))
                    encoder.submit(frame.pixels)
                    previous = frame
                if (camera.error is not None or camera.dropped or camera.captured != FRAME_COUNT
                        or len(ledger) != FRAME_COUNT):
                    raise RuntimeError(f"Shutter trial camera acquisition incomplete: kept {len(ledger)}/{FRAME_COUNT}, "
                                       f"queue drops {camera.dropped}") from camera.error
        print("CUE CAPTURE_FINISHED", flush=True)
    finally:
        write_rows(target / "frames.csv", HEADER, ledger)

    elapsed_ns = ledger[-1][2] - ledger[0][2]
    fps = (FRAME_COUNT - 1) * 1e9 / elapsed_ns
    if not 29.5 <= fps <= 30.5:
        raise ValueError(f"Shutter trial camera cadence differs from 30 FPS: {fps:.3f}")
    video_summary = verify_video(video, size=roll.SIZE, fps=roll.FPS, frames=FRAME_COUNT)
    summary = {"frames": FRAME_COUNT, "actual_fps": fps, "camera": camera.configuration, "camera_queue_dropped": 0,
               "requested_exposure_us": exposure_us, "analogue_gain_mode": "auto", "video": video_summary}
    write_json(target / "capture.json", summary)
    return summary


def longest_miss(rows: list[dict]) -> dict:
    best = current = 0
    first = last = None
    for row in rows:
        if row["detected_54"]:
            current = 0
        else:
            current += 1
            if current > best:
                best = current
                last = row["frame_id"]
                first = last - current + 1
    return {"frames": best, "first_frame_id": first, "last_frame_id": last}


def summarize(records: list[dict]) -> dict:
    detected = sum(row["detected_54"] for row in records)
    result = {"frames": len(records), "detected_54": detected, "detection_rate": detected / len(records),
              "longest_detection_miss": longest_miss(records)}
    for key in ("exposure_us", "analogue_gain", "digital_gain"):
        values = [row[key] for row in records if row[key] is not None]
        result[key] = {"samples": len(values), "min": min(values), "median": median(values), "max": max(values)} if values else None
    return result


def score_arm(target: Path) -> dict:
    records = []
    frames = decode_video(target / "raw.mp4", roll.FPS, roll.SIZE)
    for row, frame in zip(rows(target / "frames.csv"), frames, strict=True):
        corners = c01_model.detect(frame)
        count = 0 if corners is None else len(corners)
        records.append({"frame_id": int(row["frame_id"]), "sensor_ns": int(row["sensor_ns"]), "phase": row["phase"],
                        "exposure_us": int(row["exposure_us"]),
                        "analogue_gain": float(row["analogue_gain"]) if row["analogue_gain"] else None,
                        "digital_gain": float(row["digital_gain"]) if row["digital_gain"] else None,
                        "detected_corner_count": count, "detected_54": count == 54})
    if len(records) != FRAME_COUNT:
        raise ValueError("Shutter trial detection ledger does not cover the capture")
    write_rows(target / "detections.csv", tuple(records[0]), (record.values() for record in records))
    motion = [row for row in records if row["phase"] in MOTION_PHASES]
    for row in motion:
        validate_gain_metadata(row["frame_id"], row["analogue_gain"], row["digital_gain"])
    return {"motion": summarize(motion),
            "by_phase": {phase: summarize([row for row in motion if row["phase"] == phase]) for phase in MOTION_PHASES}}


def compare(target: Path, intrinsics: dict, c01_manifest: str) -> dict:
    arms = {"auto": None, "fixed-9ms": FIXED_EXPOSURE_US}
    acquisitions = {}
    for label, exposure in arms.items():
        day3.require_ready(f"C02 shutter comparison / {label}", "11 seconds.",
                           "Keep the checkerboard and lighting fixed. Start still, then follow PITCH and YAW.")
        acquisitions[label] = capture_arm(target / label, intrinsics["camera_signature"], exposure)
    metrics = {label: score_arm(target / label) | {"acquisition": acquisitions[label]} for label in arms}
    measured = metrics["fixed-9ms"]["motion"]["exposure_us"]
    reached = fixed_exposure_in_range(measured["min"], measured["max"])
    auto_motion, fixed_motion = (metrics[label]["motion"] for label in arms)
    write_json(target / "comparison.json", {
        "c01_manifest_sha256": c01_manifest, "board": intrinsics["board"], "camera_signature": intrinsics["camera_signature"],
        "motion_phases": list(MOTION_PHASES), "requested_fixed_exposure_us": FIXED_EXPOSURE_US,
        "expected_fixed_exposure_us_range": list(TRIAL_RANGE_US), "fixed_exposure_in_range": reached,
        "arms": metrics, "fixed_minus_auto_detection_rate": fixed_motion["detection_rate"] - auto_motion["detection_rate"],
        "fixed_minus_auto_longest_miss_frames": (fixed_motion["longest_detection_miss"]["frames"]
                                               - auto_motion["longest_detection_miss"]["frames"]),
    })
    return {"acceptance": "PASS" if reached else "FAIL", "fixed_exposure_in_range": reached,
            "auto_detection_rate": auto_motion["detection_rate"], "fixed_detection_rate": fixed_motion["detection_rate"],
            "auto_longest_miss_frames": auto_motion["longest_detection_miss"]["frames"],
            "fixed_longest_miss_frames": fixed_motion["longest_detection_miss"]["frames"]}
