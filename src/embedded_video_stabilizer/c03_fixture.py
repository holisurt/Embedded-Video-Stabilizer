"""Analytic camera/IMU fixture and decoded-pixel evaluation for C03."""

from dataclasses import asdict
from itertools import zip_longest
from pathlib import Path

import cv2
import numpy as np

from embedded_video_stabilizer.recording import (
    decode_video, frame_pts_ns, read_json, rows, software_writer, staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix
from embedded_video_stabilizer.sync import ClockDomain, TimestampQuality

SCENARIOS = ("stationary", "x", "y", "z", "xyz")
ORIGIN_NS = 8_000_000_000_123_456_789
IMU_PERIOD_NS = 5_000_000
IMU_START_NS = -40_000_000
BIAS = np.array([.039, -.027, .018])
DISTORTION = np.array([-.083, .015, .001, -.0014, .0])


def analytic_motion(time_s: float, scenario: str) -> tuple[np.ndarray, np.ndarray]:
    """Return R_z(z) R_y(y) R_x(x) and its camera body rate in rad/s."""
    active = np.array([scenario in ("xyz", axis) for axis in "xyz"])
    amplitude = np.radians([3.2, 3.7, 3.9]) * active
    frequency = 2 * np.pi * np.array([2.2, 3.1, 4.3])
    angle = amplitude * np.sin(frequency * time_s)
    dx, dy, dz = amplitude * frequency * np.cos(frequency * time_s)
    cx, cy, cz = np.cos(angle)
    sx, sy, sz = np.sin(angle)
    rx = np.array([[1., 0, 0], [0, cx, -sx], [0, sx, cx]])
    ry = np.array([[cy, 0, sy], [0, 1., 0], [-sy, 0, cy]])
    rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1.]])
    # Derivative of the ordered matrix product, expressed in current camera axes.
    omega = -(np.array([0, 0, dz]) + rz @ [0, dy, 0] + rz @ ry @ [dx, 0, 0])
    return rz @ ry @ rx, omega


def scene(size: tuple[int, int], seed: int) -> tuple[np.ndarray, np.ndarray, int]:
    width, height = size
    margin = max(size) // 3
    rng = np.random.default_rng(seed)
    texture = rng.integers(45, 185, (height + 2 * margin, width + 2 * margin), dtype=np.uint8)
    texture = cv2.GaussianBlur(texture, (7, 7), 0)
    image = cv2.cvtColor(texture, cv2.COLOR_GRAY2BGR)
    step = max(12, height // 9)
    for x in range(margin % step, image.shape[1], step):
        cv2.line(image, (x, 0), (x, image.shape[0] - 1), (97, 114, 125), 1)
    for y in range(margin % step, image.shape[0], step):
        cv2.line(image, (0, y), (image.shape[1] - 1, y), (86, 111, 100), 1)
    for x, y in rng.integers([0, 0], [image.shape[1], image.shape[0]], (130, 2)):
        tint = int(rng.integers(80, 240))
        cv2.rectangle(image, (int(x), int(y)), (int(x + step // 5), int(y + step // 5)), (tint, tint, 45), -1)
    points = np.array([(round(width*x), round(height*y)) for y in (.27, .50, .73) for x in (.26, .50, .74)])
    radius = max(4, height // 85)
    for x, y in points + margin:
        cv2.circle(image, (int(x), int(y)), radius + 3, (14, 14, 14), -1)
        cv2.circle(image, (int(x), int(y)), radius, (255, 15, 255), -1)
    return image, points.astype(float), margin


def generate_fixture(target: Path, *, scenario: str, size: tuple[int, int], fps: int,
                     seconds: int, seed: int, offset_ns: int) -> None:
    if scenario not in SCENARIOS or seconds <= 0 or seed < 0 or min(size) < 96:
        raise ValueError("Expected a supported scenario, positive duration, nonnegative seed and at least 96 px per axis")
    width, height = size
    count = seconds * fps
    timestamps = [frame_pts_ns(i, fps) for i in range(count)]
    K = np.array([[width * .88, 0., (width - 1) / 2], [0., width * .86, (height - 1) / 2], [0., 0., 1.]])
    R_ci = cv2.Rodrigues(np.array([.31, -.41, .23]))[0]
    identity_time = analytic_motion(IMU_START_NS * 1e-9, scenario)[0]
    session = f"c03-synthetic-{scenario}-{seed}-{width}x{height}-{fps}-{seconds}s-{offset_ns}ns"
    cam = ClockDomain("c03_camera", "synthetic", session, ORIGIN_NS, "instantaneous render", TimestampQuality.SYNTHETIC)
    imu = ClockDomain("c03_imu", "synthetic", session, ORIGIN_NS - offset_ns,
                      "analytic body rate", TimestampQuality.SYNTHETIC)
    board, landmarks, margin = scene(size, seed)
    xy = np.moveaxis(np.indices((height, width), dtype=float)[::-1], 0, -1).reshape(-1, 1, 2)
    normalized = cv2.undistortPoints(xy, K, DISTORTION).reshape(height, width, 2)
    rays = np.dstack((normalized, np.ones((height, width))))
    with staged_directory(target) as stage:
        rotations = []
        with software_writer(stage / "raw.mp4", fps, size) as writer:
            for t in timestamps:
                R, _ = analytic_motion(t * 1e-9, scenario)
                projected = (rays @ R) @ K.T
                uv = (projected[..., :2] / projected[..., 2:3] + margin).astype(np.float32)
                writer.write(cv2.remap(board, uv[..., 0], uv[..., 1], cv2.INTER_LINEAR))
                rotations.append(R)
        write_rows(stage / "frames.csv", ("frame_id", "sensor_timestamp_ns", "exposure_us", "sensor_clock",
                                          "status", "container_pts_ns"),
                   ((i, ORIGIN_NS + t, 0, cam.name, "ok", t) for i, t in enumerate(timestamps)))
        last = timestamps[-1] + 40_000_000 + IMU_PERIOD_NS
        write_rows(stage / "imu.csv", ("sample_id", "timestamp_ns", "gx_rad_s", "gy_rad_s", "gz_rad_s",
                                       "sensor_clock", "timestamp_quality", "status"),
                   ((i, ORIGIN_NS + t - offset_ns, *(R_ci.T @ analytic_motion(t * 1e-9, scenario)[1] + BIAS),
                     imu.name, "synthetic", "ok") for i, t in enumerate(range(IMU_START_NS, last, IMU_PERIOD_NS))))
        world = (np.linalg.inv(K) @ np.column_stack((landmarks, np.ones(len(landmarks)))).T).T
        write_json(stage / "truth.json", {
            "world_rays": world.tolist(), "reference_landmarks_px": landmarks.tolist(),
            "world_to_camera": np.asarray(rotations).tolist(), "initial_imu_time_camera_pose": identity_time.tolist(),
        })
        write_json(stage / "calibration.json", {
            "schema_version": 1, "status": "synthetic", "image_size_px": list(size),
            "K": K.tolist(), "D": DISTORTION.tolist(), "distortion_model": "opencv", "R_ci": R_ci.tolist(),
            "gyro_bias_rad_s": BIAS.tolist(), "imu_to_camera_offset_ns": offset_ns,
            "provenance": {"session_id": session, "source": "analytic C03 fixture",
                           "gyro_bias_source": "injected constant in synthetic IMU coordinates"},
        })
        write_json(stage / "metadata.json", {
            "schema_version": 1, "status": "synthetic", "session_id": session, "scenario": scenario,
            "seed": seed, "image_size_px": list(size), "fps": fps, "frame_count": count,
            "same_motion": True, "clock_alignment_provenance": "injected signed constant offset",
            "camera_clock": asdict(cam), "imu_clock": asdict(imu), "max_imu_gap_ns": 7_500_000,
            "max_frame_gap_ns": frame_pts_ns(1, fps) * 3 // 2,
            "declared_lost_frames": 0, "declared_lost_samples": 0,
        })


def rms(vectors: np.ndarray, axis: int | None = None) -> np.ndarray:
    return np.sqrt(np.mean(np.square(vectors), axis=axis))


def marker_centers(frame: np.ndarray, expected: np.ndarray, common: np.ndarray) -> np.ndarray:
    b, g, r = cv2.split(frame)
    mask = ((b > 160) & (r > 160) & (g < 100) & common).astype(np.uint8)
    _, _, areas, centers = cv2.connectedComponentsWithStats(mask)
    centers = centers[(areas[:, cv2.CC_STAT_AREA] >= 6) & (areas[:, cv2.CC_STAT_AREA] < 400)]
    if len(centers) < len(expected):
        raise ValueError("A ground-truth marker was lost in the common valid region")
    distance = np.linalg.norm(expected[:, None] - centers[None], axis=2)
    nearest = distance.argmin(axis=1)
    if len(np.unique(nearest)) != len(expected):
        raise ValueError("Synthetic marker correspondence is ambiguous")
    return centers[nearest]


def evaluate_fixture(dataset: Path, result: Path) -> dict:
    meta = read_json(dataset / "metadata.json")
    truth = read_json(dataset / "truth.json")
    p = read_json(result / "processing.json")
    size = tuple(meta["image_size_px"])
    K = np.asarray(p["rectified_K"])
    common = cv2.imread(str(result / "common-valid-mask.png"), cv2.IMREAD_GRAYSCALE) > 0
    world = np.asarray(truth["world_rays"])
    scene_points = np.asarray(truth["reference_landmarks_px"])
    center = (np.asarray(size) - 1) / 2
    zoom = p["crop_zoom"]
    expected_neutral = center + zoom * (scene_points - center)
    initial = np.asarray(truth["initial_imu_time_camera_pose"])
    observed_R, stabilized_R, true_R, measured_errors, errors_before, errors_after = [], [], [], [], [], []
    paths = [result / n for n in ("raw-reference.mp4", "stabilized.mp4")]
    before_frames, after_frames = (decode_video(path, meta["fps"], size) for path in paths)
    ledger = rows(result / "orientations.csv")
    for i, values in enumerate(zip_longest(before_frames, after_frames, ledger, truth["world_to_camera"])):
        before, after, record, exact = values
        if any(v is None for v in values) or int(record["frame_id"]) != i:
            raise ValueError("C03 fixture and processed frames do not align")
        exact = np.asarray(exact)
        R, S = [to_rotation_matrix([float(record[f"{name}_{a}"]) for a in "wxyz"])
                for name in ("measured", "smoothed")]
        projected, _ = cv2.projectPoints(world, cv2.Rodrigues(exact)[0], np.zeros(3), K, None)
        expected_raw = center + zoom * (projected.reshape(-1, 2) - center)
        raw_markers = marker_centers(before, expected_raw, common)
        stable_markers = marker_centers(after, expected_neutral, common)
        measured_errors.append(raw_markers - expected_raw)
        errors_before.append(raw_markers - expected_neutral)
        errors_after.append(stable_markers - expected_neutral)
        true_R.append(exact)
        observed_R.append(R @ initial)
        stabilized_R.append(S @ R.T @ exact)

    def log_deg(matrices: np.ndarray) -> np.ndarray:
        return np.degrees(np.stack([cv2.Rodrigues(m)[0].ravel() for m in matrices]))

    pose_error = log_deg(np.asarray(observed_R) @ np.asarray(true_R).swapaxes(-1, -2))
    raw_tracking = float(rms(np.linalg.norm(measured_errors, axis=-1)))
    before_px = float(rms(np.linalg.norm(errors_before, axis=-1)))
    after_px = float(rms(np.linalg.norm(errors_after, axis=-1)))
    raw_axis = rms(log_deg(np.asarray(true_R)), axis=0).tolist()
    stable_axis = rms(log_deg(np.asarray(stabilized_R)), axis=0).tolist()
    checks = {"pose_max_error_le_0.10_deg": bool(np.max(np.linalg.norm(pose_error, axis=1)) <= .10),
              "raw_decoded_marker_error_le_0.75_px": raw_tracking <= .75,
              "all_frames_and_markers_scored": len(true_R) == meta["frame_count"],
              "common_valid_fraction_ge_0.80": p["common_valid_fraction"] >= .80}
    if meta["scenario"] == "stationary":
        checks["stationary_pixel_rms_le_0.75_px"] = after_px <= .75
    else:
        checks["pixel_rms_reduced_at_least_65_percent"] = after_px <= .35 * before_px
        checks["active_axis_rms_reduced_at_least_65_percent"] = all(
            after <= .35 * before for before, after in zip(raw_axis, stable_axis, strict=True) if before > .1)
    report = {
        "status": "PASS" if all(checks.values()) else "FAIL", "scope": "synthetic C03 only", "scenario": meta["scenario"],
        "checks": checks, "pose_estimate_max_error_deg": float(np.max(np.linalg.norm(pose_error, axis=1))),
        "orientation_rms_deg": {"component_order": "camera X pitch, Y yaw, Z roll",
                                "before": raw_axis, "after": stable_axis},
        "landmark_error_rms_px": {"before": before_px, "after": after_px, "raw_vs_render_truth": raw_tracking},
        "frames_scored": len(true_R), "landmarks_per_frame": len(world), "warp_and_crop": p,
    }
    write_json(result / "metrics.json", report)
    return report
