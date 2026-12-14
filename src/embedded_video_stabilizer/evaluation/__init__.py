"""Quantitative evaluation on paired, timestamp-matched synthetic clips."""

from itertools import zip_longest
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.recording import decode_video, frame_pts_ns, load_replay, read_json, rows, write_json
from embedded_video_stabilizer.stab.warp import center_zoom


def _jitter_deg_s(quaternions: NDArray[np.float64], timestamps: tuple[int, ...]) -> float:
    """RMS successive interval velocity change, using shortest quaternion increments."""
    a, b = quaternions[:-1], quaternions[1:]
    # Vector part of b * conjugate(a), expressed in camera axes.
    vector = a[:, :1]*b[:, 1:] - b[:, :1]*a[:, 1:] - np.cross(b[:, 1:], a[:, 1:])
    scalar = np.sum(a*b, axis=1)
    vector[scalar < 0] *= -1
    lengths = np.linalg.norm(vector, axis=1)
    angles = 2 * np.arctan2(lengths, np.abs(scalar))
    rate_scale = np.divide(angles, lengths, out=np.zeros_like(angles), where=lengths > 0)
    dt_s = np.array([right - left for left, right in zip(timestamps, timestamps[1:])]) * 1e-9
    velocity = vector * (np.rad2deg(rate_scale) / dt_s)[:, None]
    return float(np.sqrt(np.mean(np.sum(np.diff(velocity, axis=0)**2, axis=1))))


def _marker_center(image: NDArray[np.uint8]) -> NDArray[np.float64]:
    channels = image.astype(np.int16)
    mask = (channels[..., 0] - channels[..., 1] > 70) & (channels[..., 2] - channels[..., 1] > 70)
    y, x = np.nonzero(mask)
    if len(x) < 8:
        raise ValueError("The synthetic magenta marker could not be tracked")
    return np.array([x.mean(), y.mean()])


def _angle_error_deg(measured: NDArray[np.float64], truth: NDArray[np.float64]) -> NDArray[np.float64]:
    # Quaternion chord distance is well conditioned for small relative angles.
    sign = np.where(np.sum(measured * truth, axis=1) < 0, -1, 1)
    return np.rad2deg(4 * np.arcsin(np.clip(np.linalg.norm(measured - sign[:, None]*truth, axis=1)/2, 0, 1)))


def _reduction(raw: float, stabilized: float) -> float | None:
    return 100 * (1 - stabilized / raw) if raw > 1e-8 else None


def _gate_results(metrics: dict, profile: dict) -> dict[str, bool]:
    scenario = metrics["scenario"]
    settings = profile["stabilization"]
    frames = metrics["decoded_frames"]
    default_workload = (
        metrics["image_size_px"] == [1280, 720] and metrics["fps"] == 30
        and settings["lookahead_frames"] == 15 and settings["strength"] == 0.5
        and settings["crop_zoom"] == 1.15 and profile["runtime"]["frame_queue_capacity"] == 24
        and metrics["nominal_imu_hz"] == 200
    )
    checks = {
        "default_workload": default_workload,
        "frame_accounting": frames == {"raw": 150, "stabilized": 150}
        and metrics["dropped_frames"] == metrics["rejected_frames"] == 0,
        "orientation_max_error_le_0_03_deg": metrics["orientation_error_deg"]["max"] <= 0.03,
        "marker_coverage": metrics["marker"]["tracked_pairs"] == 150,
        "max_invalid_area_le_0_1_pct": metrics["border"]["max_invalid_fraction"] <= 0.001,
    }
    if scenario == "stationary":
        checks["stationary_jitter"] = max(metrics["jitter_deg_s"].values()) <= 1e-6
        checks["stationary_no_invalid_pixels"] = metrics["border"]["max_invalid_fraction"] == 0
    else:
        jitter, marker = metrics["jitter_reduction_percent"], metrics["marker"]["reduction_percent"]
        checks["jitter_reduction_ge_35_pct"] = jitter is not None and jitter >= 35
        checks["marker_reduction_ge_25_pct"] = marker is not None and marker >= 25
    if scenario == "deliberate":
        slope = metrics["deliberate_roll_deg_s"]
        checks["intentional_slope_preserved_within_5_pct"] = (
            abs(slope["expected"] - 3) < 1e-12
            and abs(slope["stabilized"] - slope["expected"]) <= 0.15
        )
    return checks


def evaluate_synthetic(dataset: Path, target: Path, *, check: bool) -> dict:
    started = perf_counter()
    processing = read_json(target / "processing.json")
    replay = load_replay(dataset, processing["config"])
    metadata, cal, timestamps = replay.metadata, replay.calibration, replay.frame_timestamps_ns
    size = cal.image_size_px
    fps = metadata["fps"]
    scenario = metadata.get("scenario")
    if (scenario not in ("stationary", "shake", "deliberate") or processing["status"] != "synthetic"
            or metadata["status"] != "synthetic" or processing["session_id"] != metadata["session_id"]):
        raise ValueError("Evaluation requires outputs from the same labeled synthetic fixture")
    count = len(timestamps)
    if count < 3 or processing["input_frames"] != count or processing["emitted_frames"] != count:
        raise ValueError("Evaluation requires at least three corresponding input and output frames")

    diagnostics = list(rows(target / "orientations.csv"))
    truth_rows = list(rows(dataset / "truth.csv"))
    if len(diagnostics) != count or len(truth_rows) != count:
        raise ValueError("Orientation or truth count differs from video metadata")
    for fid, (diagnostic, truth) in enumerate(zip(diagnostics, truth_rows)):
        if (int(diagnostic["frame_id"]) != fid or int(truth["frame_id"]) != fid
                or int(diagnostic["timestamp_ns"]) != timestamps[fid]
                or int(truth["timestamp_ns"]) != timestamps[fid]
                or int(diagnostic["container_pts_ns"]) != frame_pts_ns(fid, fps)):
            raise ValueError("Evaluation found mismatched frame IDs or timestamps")

    def quaternions(records: list[dict[str, str]], prefix: str) -> NDArray[np.float64]:
        values = np.array([[float(row[prefix + component]) for component in "wxyz"] for row in records])
        if not np.isfinite(values).all() or not np.allclose(
            np.linalg.norm(values, axis=1), 1, atol=1e-9, rtol=0
        ):
            raise ValueError("Evaluation requires finite unit quaternions")
        return values

    measured = quaternions(diagnostics, "measured_")
    smoothed = quaternions(diagnostics, "smoothed_")
    truth = quaternions(truth_rows, "")
    intent = np.array([float(row["intentional_roll_rad"]) for row in truth_rows])
    invalid_fraction = np.array([float(row["invalid_fraction"]) for row in diagnostics])
    if not np.isfinite(intent).all() or not np.all((0 <= invalid_fraction) & (invalid_fraction <= 1)):
        raise ValueError("Invalid diagnostic roll or border data")
    error = _angle_error_deg(measured, truth)
    raw_jitter, stabilized_jitter = (_jitter_deg_s(q, timestamps) for q in (measured, smoothed))

    crop = processing["config"]["stabilization"]["crop_zoom"]
    crop_matrix = center_zoom(size, crop)
    center = (np.array(size) - 1) / 2
    marker = np.array(metadata["marker_reference_xy_px"], dtype=float) - center
    raw_marker, stabilized_marker = [], []
    comparison = None
    max_raw_residual = -1.0
    for fid, (raw, stabilized) in enumerate(zip_longest(
        decode_video(dataset / "raw.mp4", fps, size),
        decode_video(target / "stabilized.mp4", fps, size),
    )):
        if raw is None or stabilized is None or fid >= count:
            raise ValueError("Decoded video counts do not match paired timestamps")
        comparable_raw = cv2.warpAffine(raw, crop_matrix[:2], size, flags=cv2.INTER_LINEAR)
        cos, sin = np.cos(intent[fid]), np.sin(intent[fid])
        expected = center + crop * (np.array([[cos, sin], [-sin, cos]]) @ marker)
        raw_marker.append(float(np.linalg.norm(_marker_center(comparable_raw) - expected)))
        stabilized_marker.append(float(np.linalg.norm(_marker_center(stabilized) - expected)))
        if raw_marker[-1] > max_raw_residual:
            comparison = np.hstack((comparable_raw, stabilized))
            max_raw_residual = raw_marker[-1]
    if len(raw_marker) != count:
        raise ValueError("Decoded video counts do not match paired timestamps")
    raw_rms = float(np.sqrt(np.mean(np.square(raw_marker))))
    stabilized_rms = float(np.sqrt(np.mean(np.square(stabilized_marker))))
    if not cv2.imwrite(str(target / "comparison.png"), comparison):
        raise OSError("Could not write comparison image")

    metrics = {
        **processing, "scenario": scenario, "seed": metadata["seed"], "fps": fps,
        "image_size_px": list(size), "nominal_imu_hz": metadata["nominal_imu_hz"],
        "decoded_frames": {"raw": len(raw_marker), "stabilized": len(stabilized_marker)},
        "orientation_error_deg": {"rms": float(np.sqrt(np.mean(error**2))), "max": float(error.max())},
        "jitter_deg_s": {"raw": raw_jitter, "stabilized": stabilized_jitter},
        "jitter_reduction_percent": _reduction(raw_jitter, stabilized_jitter),
        "border": {"zoom": crop, "zoom_only_retained_area_fraction": 1 / crop**2,
                   "mean_invalid_fraction": float(invalid_fraction.mean()),
                   "max_invalid_fraction": float(invalid_fraction.max())},
        "marker": {"tracked_pairs": len(raw_marker), "raw_crop_matched_rms_px": raw_rms,
                   "stabilized_rms_px": stabilized_rms,
                   "reduction_percent": None if scenario == "stationary" else _reduction(raw_rms, stabilized_rms)},
        "generation_wall_s": metadata["generation_wall_s"],
    }
    if scenario == "deliberate":
        window = processing["config"]["stabilization"]["lookahead_frames"]
        interior = slice(window, count-window)
        if count - 2*window < 2:
            raise ValueError("Deliberate motion clip requires at least two full-window frames")
        seconds = np.array([(timestamp - timestamps[0])*1e-9 for timestamp in timestamps])
        def slope(q: NDArray[np.float64]) -> float:
            angle = -np.rad2deg(np.unwrap(2*np.arctan2(q[:, 3], q[:, 0])))
            return float(np.polyfit(seconds[interior], angle[interior], 1)[0])
        metrics["deliberate_roll_deg_s"] = {
            "expected": metadata["intentional_roll_deg_s"], "raw": slope(measured),
            "stabilized": slope(smoothed),
        }
    checks = _gate_results(metrics, processing["config"]) if check else {}
    status = ("PASS" if all(checks.values()) else "FAIL") if check else "SKIPPED"
    metrics.update(acceptance_status=status, gates=checks, evaluation_wall_s=perf_counter()-started)
    write_json(target / "metrics.json", metrics)
    return metrics
