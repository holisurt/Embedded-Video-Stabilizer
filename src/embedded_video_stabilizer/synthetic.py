"""Generate an analytic roll fixture independently of the stabilization math."""

from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.recording import (
    SOFTWARE_ENCODER, frame_pts_ns, profile_git_state, software_writer, staged_directory,
    write_json, write_rows,
)
from embedded_video_stabilizer.sync import ClockDomain, TimestampQuality

SCENARIOS = ("stationary", "shake", "deliberate")
FRAME_ORIGIN_NS = 8_000_000_000_123_456_789
IMU_PERIOD_NS = 5_000_000
BIAS = np.array([0.04, -0.03, 0.02])
R_CI = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]])


def _textured_scene(
    size: tuple[int, int], seed: int, marker: tuple[int, int]
) -> NDArray[np.uint8]:
    width, height = size
    rng = np.random.default_rng(seed)
    texture = rng.integers(25, 220, (height, width), dtype=np.uint8)
    texture = cv2.GaussianBlur(texture, (5, 5), 0)
    for _ in range(140):
        x, y = (int(rng.integers(dimension)) for dimension in size)
        radius = int(rng.integers(2, max(3, min(size) // 28)))
        color = int(rng.integers(25, 230))
        cv2.circle(texture, (x, y), radius, color, -1)
    frame = cv2.cvtColor(texture, cv2.COLOR_GRAY2BGR)
    cv2.circle(frame, marker, max(4, min(size) // 45), (255, 0, 255), -1)
    return frame


def generate_dataset(
    target: Path, config: dict, *, scenario: str, seed: int, seconds: int
) -> dict:
    if scenario not in SCENARIOS or seconds <= 0 or seed < 0:
        raise ValueError("A supported scenario, nonnegative seed and positive duration are required")
    started = perf_counter()
    camera = config["camera"]
    width, height, fps = camera["width"], camera["height"], camera["target_fps"]
    if min(width, height) < 64:
        raise ValueError("Synthetic textured frames require dimensions of at least 64 pixels")
    size = (width, height)
    count = seconds * fps
    marker = (int(width * 0.69), int(height * 0.35))
    origin = FRAME_ORIGIN_NS
    center = ((width - 1) / 2, (height - 1) / 2)
    offset = -12_250_000 if scenario == "deliberate" else 7_250_000
    scenario_id = f"synthetic-{scenario}-{seed}-{width}x{height}-{fps}-{seconds}s"
    camera_clock = ClockDomain("synthetic_camera", "synthetic", scenario_id, origin,
                               "instantaneous rendered pose", TimestampQuality.SYNTHETIC)
    imu_clock = ClockDomain("synthetic_imu", "synthetic", scenario_id, origin-offset,
                            "instantaneous body rate", TimestampQuality.SYNTHETIC)
    slope = np.deg2rad(3 if scenario == "deliberate" else 0)
    amplitude = np.deg2rad(0 if scenario == "stationary" else 2)
    frequency = 2 * np.pi * 5

    def angle(relative_s: float) -> float:
        return float(slope * relative_s + amplitude * np.sin(frequency * relative_s))

    focal = max(size) * 0.9
    calibration = {
        "schema_version": 1, "status": "synthetic", "image_size_px": list(size),
        "K": [[focal, 0, center[0]], [0, focal, center[1]], [0, 0, 1]],
        "D": [0.0] * 5, "distortion_model": "rectified", "R_ci": R_CI.tolist(),
        "gyro_bias_rad_s": BIAS.tolist(), "imu_to_camera_offset_ns": offset,
        "rolling_shutter_readout_ns": None,
        "provenance": {
            "session_id": scenario_id, "source": "analytic Z-roll fixture",
            "gyro_bias_source": "injected constant in synthetic IMU coordinates",
        },
    }
    metadata = {
        "schema_version": 1, "session_id": scenario_id, "status": "synthetic",
        "scenario": scenario, "seed": seed, "fps": fps, "frame_count": count,
        "image_size_px": list(size), "nominal_imu_hz": 200,
        "clock_alignment_provenance": "injected signed constant offset",
        "same_motion": True, "camera_clock": asdict(camera_clock), "imu_clock": asdict(imu_clock),
        "max_imu_gap_ns": 7_500_000, "max_frame_gap_ns": 3 * frame_pts_ns(1, fps) // 2,
        "declared_lost_frames": 0, "declared_lost_samples": 0, "encoding": SOFTWARE_ENCODER,
        "git": profile_git_state(), "marker_reference_xy_px": marker,
        "intentional_roll_deg_s": float(np.rad2deg(slope)),
    }
    frame_times = [frame_pts_ns(i, fps) for i in range(count)]
    final_sample = (frame_times[-1] // IMU_PERIOD_NS + 1) * IMU_PERIOD_NS
    scene = _textured_scene(size, seed, marker)
    with staged_directory(target) as stage:
        with software_writer(stage / "raw.mp4", fps, size) as writer:
            for relative in frame_times:
                # OpenCV's positive image angle maps a rightward ray up: Rz(-theta).
                forward = cv2.getRotationMatrix2D(center, np.rad2deg(angle(relative * 1e-9)), 1)
                frame = cv2.warpAffine(scene, forward, size, flags=cv2.INTER_LINEAR,
                                       borderMode=cv2.BORDER_REFLECT_101)
                writer.write(frame)
        write_rows(
            stage / "frames.csv",
            ("frame_id", "sensor_timestamp_ns", "exposure_us", "sensor_clock", "status", "container_pts_ns"),
            ((i, origin + t, 0, camera_clock.name, "ok", t) for i, t in enumerate(frame_times)),
        )
        gyro_rows = []
        for i, relative in enumerate(range(0, final_sample + 1, IMU_PERIOD_NS)):
            camera_rate = [0, 0, slope + amplitude * frequency * np.cos(relative * 1e-9 * frequency)]
            imu_rate = R_CI.T @ camera_rate + BIAS
            gyro_rows.append((i, origin + relative - offset, *imu_rate, imu_clock.name, "synthetic", "ok"))
        write_rows(
            stage / "imu.csv",
            ("sample_id", "timestamp_ns", "gx_rad_s", "gy_rad_s", "gz_rad_s",
             "sensor_clock", "timestamp_quality", "status"),
            gyro_rows,
        )
        truth = []
        for i, relative in enumerate(frame_times):
            seconds_at_frame = relative * 1e-9
            half = -angle(seconds_at_frame) / 2
            truth.append((i, origin + relative, np.cos(half), 0, 0, np.sin(half), slope*seconds_at_frame))
        write_rows(stage / "truth.csv",
                   ("frame_id", "timestamp_ns", "w", "x", "y", "z", "intentional_roll_rad"), truth)
        write_json(stage / "calibration.json", calibration)
        metadata["generation_wall_s"] = perf_counter() - started
        write_json(stage / "metadata.json", metadata)
    return metadata
