"""C02 checkerboard pose tracking and three-axis rotation/time calibration."""

from collections import deque
from dataclasses import dataclass
from math import ceil
from typing import Iterable

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.imu import IMU_GAP_NS
from scripts import c01_model

F64 = NDArray[np.float64]
PointArray = NDArray[np.float32] | F64
OFFSETS_NS = tuple(range(-40_000_000, 40_000_001, 1_000_000))
REFERENCE_NS = -3_000_000
LIMITS = {
    "min_adjacent_pair_fraction": .85,
    "max_missing_pose_frames": 4,
    "max_pose_reprojection_rms_px": 1.0,
    "pose_candidate_margin_px": .15,
    "max_rotation_step_deg": 8.0,
    "max_translation_step_depth_fraction": .15,
    "min_rate_axis_rms_deg_s": 5.0,
    "min_rate_principal_rms_deg_s": 3.0,
    "min_imu_rate_hz": 195.0,
    "max_imu_rate_hz": 205.0,
    "max_rotation_rms_deg": .25,
    "max_rotation_p95_deg": .50,
    "max_repeat_rotation_deg": 3.0,
    "max_repeat_offset_ns": 6_000_000,
    "max_sensitivity_width_ns": 12_000_000,
    "min_offset_rms_tolerance_deg": .001,
    "relative_offset_rms_tolerance": .10,
}


def exp_rot(vectors: F64) -> F64:
    """Rodrigues exponential of rotation vectors in radians, with batch dimensions."""
    x, y, z = np.moveaxis(vectors, -1, 0)
    zero = np.zeros_like(x)
    cross = np.stack((zero, -z, y, z, zero, -x, -y, x, zero), axis=-1).reshape(vectors.shape[:-1] + (3, 3))
    angle = np.linalg.norm(vectors, axis=-1)[..., None, None]
    return np.eye(3) + np.sinc(angle / np.pi) * cross + .5 * np.sinc(angle / (2*np.pi))**2 * (cross @ cross)


def rotation_angle(rotations: F64) -> F64:
    skew = rotations - rotations.swapaxes(-1, -2)
    sine = np.linalg.norm(skew[..., (2, 0, 1), (1, 2, 0)], axis=-1) / 2
    cosine = (np.trace(rotations, axis1=-2, axis2=-1) - 1) / 2
    return np.arctan2(sine, cosine)


def small_rotation_vectors(rotations: F64) -> F64:
    """Logarithm for adjacent physical samples, safely away from a half turn."""
    angle = rotation_angle(rotations)
    if np.any(angle >= np.pi / 2):
        raise ValueError("Adjacent rotation exceeds the supported logarithm range")
    skew = rotations - rotations.swapaxes(-1, -2)
    return skew[..., (2, 0, 1), (1, 2, 0)] / (2 * np.sinc(angle / np.pi)[..., None])


@dataclass(frozen=True)
class BoardPose:
    rotation: F64
    translation_mm: F64
    rms_px: float
    reversed_order: bool


def pose_step(pose: BoardPose, previous: BoardPose) -> tuple[float, float]:
    angle_deg = float(np.degrees(rotation_angle(pose.rotation @ previous.rotation.T)))
    translation_fraction = float(np.linalg.norm(pose.translation_mm - previous.translation_mm)
                                 / previous.translation_mm[2])
    return angle_deg, translation_fraction


def board_pose(corners: PointArray, points: PointArray, K: F64, D: F64, previous: BoardPose | None,
               frame_gap: int = 1, *, diagnostics: list[dict] | None = None) -> BoardPose | None:
    candidates = []
    # The checkerboard permits the identity and the simultaneous row/column reversal.
    for reverse in (False, True):
        xy = np.ascontiguousarray(corners[::-1] if reverse else corners)
        _, rvecs, tvecs, _ = cv2.solvePnPGeneric(points, xy, K, D, flags=cv2.SOLVEPNP_IPPE)
        for seed, (rvec, tvec) in enumerate(zip(rvecs, tvecs, strict=True)):
            trace = {"ippe_index": seed, "reversed_corner_order": reverse, "selected": False}
            seed_pose = (rvec.copy(), tvec.copy()) if diagnostics is not None else None
            good, rvec, tvec = cv2.solvePnP(points, xy, K, D, rvec, tvec, True, cv2.SOLVEPNP_ITERATIVE)
            if not good and diagnostics is None:
                continue
            if not good:
                rvec, tvec = seed_pose
            rotation = cv2.Rodrigues(rvec)[0]
            translation = tvec.ravel()
            positive_depth = not np.any((points @ rotation.T + translation)[:, 2] <= 0)
            if not positive_depth and diagnostics is None:
                continue
            projected = cv2.projectPoints(points, rvec, tvec, K, D)[0].reshape(-1, 2)
            rms = float(np.sqrt(np.mean(np.sum((projected - xy)**2, axis=1))))
            pose = BoardPose(rotation, translation, rms, reverse)
            if diagnostics is not None:
                angle, step = (None, None) if previous is None else pose_step(pose, previous)
                trace.update(refined=bool(good), positive_depth=bool(positive_depth),
                             reprojection_rms_px=rms if np.isfinite(rms) else None,
                             rotation_jump_deg=angle if angle is not None and np.isfinite(angle) else None,
                             translation_jump_depth_fraction=step if step is not None and np.isfinite(step) else None,
                             failed_checks=[])
                diagnostics.append(trace)
                if not good:
                    trace["failed_checks"].append("iterative_refinement")
                if not positive_depth:
                    trace["failed_checks"].append("positive_depth")
                if not rms <= LIMITS["max_pose_reprojection_rms_px"]:
                    trace["failed_checks"].append("reprojection_rms")
            if good and positive_depth and rms <= LIMITS["max_pose_reprojection_rms_px"]:
                candidates.append((pose, trace))
    if not candidates:
        return None
    initial, initial_trace = min(candidates, key=lambda item: item[0].rms_px)
    if previous is None:
        initial_trace["selected"] = True
        return initial

    plausible = []
    for pose, trace in candidates:
        angle_deg, translation_fraction = pose_step(pose, previous)
        checks = {
            "reprojection_margin": pose.rms_px <= initial.rms_px + LIMITS["pose_candidate_margin_px"],
            "rotation_jump": angle_deg <= frame_gap * LIMITS["max_rotation_step_deg"],
            "translation_jump": translation_fraction <= frame_gap * LIMITS["max_translation_step_depth_fraction"],
        }
        if diagnostics is not None:
            trace["failed_checks"] = [key for key, passed in checks.items() if not passed]
        if all(checks.values()):
            plausible.append((angle_deg, pose, trace))
    if not plausible:
        return None
    _, selected, selected_trace = min(plausible, key=lambda item: item[0])
    selected_trace["selected"] = True
    return selected


@dataclass(frozen=True)
class Motion:
    starts_ns: NDArray[np.int64]
    ends_ns: NDArray[np.int64]
    visual_rotation: F64  # R_CB(end) @ R_CB(start). Static board B is the world reference.


class PoseContinuityError(ValueError):
    def __init__(self, frames: list[dict], last_valid: dict | None):
        self.frames = frames
        self.last_valid = last_valid
        super().__init__(f"Checkerboard pose continuity lost at frame {frames[-1]['frame_id']}")


def corner_observation(corners: PointArray | None, width: int, height: int) -> dict:
    observation = {"detection_lost": corners is None, "detected_corner_count": 0, "corners_px": [],
                   "nearest_frame_edge": None}
    if corners is not None:
        left, top = corners.min(axis=0)
        right, bottom = corners.max(axis=0)
        margins = {"left": float(left), "top": float(top), "right": (width - 1) - float(right),
                   "bottom": (height - 1) - float(bottom)}
        edge = min(margins, key=margins.__getitem__)
        observation.update(detected_corner_count=len(corners), corners_px=corners.tolist(),
                           nearest_frame_edge={"edge": edge, "distance_px": margins[edge]},
                           frame_edge_margins_px=margins)
    return observation


def track(frames: Iterable[NDArray[np.uint8]], times_ns: tuple[int, ...], intrinsics: dict) -> tuple[Motion, dict]:
    points = c01_model.board_points(intrinsics["board"]["square_mm"])
    K, D = (np.asarray(intrinsics[key], dtype=np.float64) for key in ("K", "D"))
    previous, previous_id = None, -1
    pairs, poses = [], []
    recent: deque[dict] = deque(maxlen=7)
    last_valid = None
    for frame_id, (frame, stamp) in enumerate(zip(frames, times_ns, strict=True)):
        corners = c01_model.detect(frame)
        candidates: list[dict] = []
        frame_gap = frame_id - previous_id
        pose = None if corners is None else board_pose(
            corners, points, K, D, previous, frame_gap, diagnostics=candidates)
        height, width = frame.shape[:2]
        observation = {"frame_id": frame_id, "sensor_ns": stamp, "pose_accepted": pose is not None,
                       "frame_gap_from_last_valid": frame_gap if last_valid is not None else None,
                       "consecutive_unaccepted_frames": frame_gap if pose is None else 0,
                       "rotation_jump_limit_deg": frame_gap * LIMITS["max_rotation_step_deg"],
                       "translation_jump_limit_depth_fraction": frame_gap * LIMITS["max_translation_step_depth_fraction"],
                       "candidates": candidates, **corner_observation(corners, width, height)}
        recent.append(observation)
        if pose is None:
            if frame_gap > LIMITS["max_missing_pose_frames"]:
                raise PoseContinuityError(list(recent), last_valid)
            continue
        last_valid = observation
        if previous is not None and frame_id == previous_id + 1:
            pairs.append((times_ns[previous_id], stamp, pose.rotation @ previous.rotation.T))
        poses.append({"frame_id": frame_id, "sensor_ns": stamp, "R_CB": pose.rotation.tolist(),
                      "t_CB_mm": pose.translation_mm.tolist(), "reprojection_rms_px": pose.rms_px,
                      "reversed_corner_order": pose.reversed_order})
        previous, previous_id = pose, frame_id
    if len(pairs) < ceil((len(times_ns) - 1) * LIMITS["min_adjacent_pair_fraction"]):
        raise ValueError("Too few adjacent valid checkerboard poses")
    starts, ends, rotations = zip(*pairs, strict=True)
    return Motion(np.array(starts), np.array(ends), np.stack(rotations)), {
        "frames": len(times_ns), "valid_poses": len(poses), "adjacent_pairs": len(pairs),
        "reversed_corner_orders": sum(row["reversed_corner_order"] for row in poses), "poses": poses,
    }


class GyroTrack:
    """World-to-IMU rotations using native increments and interpolation within each sample interval."""

    def __init__(self, times_ns: NDArray[np.int64], rates_rad_s: F64):
        gaps = np.diff(times_ns)
        if (len(times_ns) < 2 or times_ns.dtype.kind not in "iu" or rates_rad_s.shape != (len(times_ns), 3)
                or not np.isfinite(rates_rad_s).all() or np.any(gaps <= 0) or np.any(gaps >= IMU_GAP_NS)):
            raise ValueError("Invalid gyro data or IMU gap at or above 10 ms")
        self.times_ns = times_ns
        self.rates = rates_rad_s
        increments = exp_rot(-.5 * (rates_rad_s[:-1] + rates_rad_s[1:]) * (gaps[:, None] * 1e-9))
        self.rotations = np.empty((len(times_ns), 3, 3))
        self.rotations[0] = np.eye(3)
        for i, increment in enumerate(increments):
            self.rotations[i+1] = increment @ self.rotations[i]

    def orientation(self, times_ns: NDArray[np.int64]) -> F64:
        if np.any(times_ns < self.times_ns[0]) or np.any(times_ns > self.times_ns[-1]):
            raise ValueError("Gyro interpolation outside common support")
        idx = np.minimum(np.searchsorted(self.times_ns, times_ns, side="right") - 1, len(self.times_ns)-2)
        elapsed = (times_ns - self.times_ns[idx])[:, None]
        fraction = elapsed / (self.times_ns[idx+1] - self.times_ns[idx])[:, None]
        average_rate = self.rates[idx] + .5 * fraction * (self.rates[idx+1] - self.rates[idx])
        return exp_rot(-average_rate * elapsed * 1e-9) @ self.rotations[idx]

    def relative(self, starts_ns: NDArray[np.int64], ends_ns: NDArray[np.int64], offset_ns: int) -> F64:
        first = self.orientation(starts_ns - offset_ns)
        second = self.orientation(ends_ns - offset_ns)
        return second @ first.swapaxes(-1, -2)


@dataclass(frozen=True)
class Prepared:
    motion: Motion
    visual_vectors: F64
    gyro_rotations: F64
    gyro_vectors: F64
    excitation: dict


def prepare(motion: Motion, times_ns: NDArray[np.int64], rates_rad_s: F64) -> Prepared:
    """Fix the same observed pairs for every offset, then precompute native gyro increments."""
    if len(times_ns) < 2 or np.any(np.diff(times_ns) <= 0):
        raise ValueError("Gyro timestamps must increase strictly")
    lower = motion.starts_ns - max(OFFSETS_NS)
    upper = motion.ends_ns - min(OFFSETS_NS)
    keep = (lower >= times_ns[0]) & (upper <= times_ns[-1])
    if np.count_nonzero(keep) < max(15, ceil(len(keep) * .95)):
        raise ValueError("Insufficient common gyro coverage across the offset search")
    motion = Motion(motion.starts_ns[keep], motion.ends_ns[keep], motion.visual_rotation[keep])
    first = max(0, int(np.searchsorted(times_ns, lower[keep].min(), side="right")) - 1)
    last = int(np.searchsorted(times_ns, upper[keep].max(), side="left")) + 1
    gyro = GyroTrack(times_ns[first:last], rates_rad_s[first:last])
    duration_s = (gyro.times_ns[-1] - gyro.times_ns[0]) * 1e-9
    rate_hz = (len(gyro.times_ns) - 1) / duration_s
    if not LIMITS["min_imu_rate_hz"] <= rate_hz <= LIMITS["max_imu_rate_hz"]:
        raise ValueError(f"Active native gyro cadence outside limits: {rate_hz:.3f} Hz")
    visual_vectors = small_rotation_vectors(motion.visual_rotation)
    visual_rates = np.degrees(visual_vectors) / ((motion.ends_ns - motion.starts_ns)[:, None] * 1e-9)
    excitation = {
        "imu_mean_hz": rate_hz, "imu_max_interval_ns": int(np.max(np.diff(gyro.times_ns))),
        "common_pairs": len(motion.starts_ns),
        "first_camera_ns": int(motion.starts_ns[0]), "last_camera_ns": int(motion.ends_ns[-1]),
    }
    for name, rates in (("camera", visual_rates), ("imu", np.degrees(gyro.rates))):
        axis_rms = np.sqrt(np.mean(rates**2, axis=0))
        principal_rms = np.linalg.svd(rates, compute_uv=False) / np.sqrt(len(rates))
        excitation[f"{name}_rate_axis_rms_deg_s"] = axis_rms.tolist()
        excitation[f"{name}_rate_principal_rms_deg_s"] = principal_rms.tolist()
        if (np.min(axis_rms) < LIMITS["min_rate_axis_rms_deg_s"]
                or np.min(principal_rms) < LIMITS["min_rate_principal_rms_deg_s"]):
            raise ValueError(f"Insufficient three-axis excitation: {name} axis RMS {axis_rms.tolist()}, "
                             f"principal RMS {principal_rms.tolist()} deg/s")
    rotations = np.stack([gyro.relative(motion.starts_ns, motion.ends_ns, offset) for offset in OFFSETS_NS])
    return Prepared(motion, visual_vectors, rotations, small_rotation_vectors(rotations), excitation)


def align(visual: F64, gyro: F64) -> F64:
    """Signed orthogonal Procrustes constrained to proper rotations."""
    u, _, vt = np.linalg.svd(visual.T @ gyro)
    u[:, -1] *= np.linalg.det(u @ vt)
    return u @ vt


def residuals(take: Prepared, index: int, R_CI: F64) -> F64:
    predicted = R_CI @ take.gyro_rotations[index] @ R_CI.T
    return np.degrees(rotation_angle(take.motion.visual_rotation @ predicted.swapaxes(-1, -2)))


def statistics(errors: F64) -> dict:
    return {"rotation_rms_deg": float(np.sqrt(np.mean(errors**2))),
            "rotation_p95_deg": float(np.percentile(errors, 95)),
            "rotation_max_deg": float(np.max(errors))}


def profile(takes: list[Prepared], fixed_R: F64 | None = None) -> tuple[dict, list[str]]:
    visual = np.concatenate([take.visual_vectors for take in takes])
    rotations, curve = [], []
    for i, offset in enumerate(OFFSETS_NS):
        rotation = fixed_R if fixed_R is not None else align(visual, np.concatenate([t.gyro_vectors[i] for t in takes]))
        errors = np.concatenate([residuals(take, i, rotation) for take in takes])
        rotations.append(rotation)
        curve.append({"offset_ns": offset, **statistics(errors)})
    best = min(range(len(curve)), key=lambda i: curve[i]["rotation_rms_deg"])
    rms = curve[best]["rotation_rms_deg"]
    tolerance = max(LIMITS["min_offset_rms_tolerance_deg"], LIMITS["relative_offset_rms_tolerance"] * rms)
    comparable = [row["offset_ns"] for row in curve if row["rotation_rms_deg"] <= rms + tolerance]
    failures = []
    if best in (0, len(curve) - 1):
        failures.append("Offset optimum at search boundary")
    if (comparable[0] == OFFSETS_NS[0] or comparable[-1] == OFFSETS_NS[-1]
            or comparable[-1] - comparable[0] > LIMITS["max_sensitivity_width_ns"]):
        failures.append("Offset sensitivity interval is too wide or reaches a search boundary")
    return {**curve[best], "R_CI": rotations[best].tolist(), "sensitivity_interval_ns": [comparable[0], comparable[-1]],
            "sensitivity_delta_rms_deg": tolerance, "roll_reference": curve[OFFSETS_NS.index(REFERENCE_NS)],
            "curve": curve}, failures


def residual_gates(metrics: dict) -> list[str]:
    if (metrics["rotation_rms_deg"] > LIMITS["max_rotation_rms_deg"]
            or metrics["rotation_p95_deg"] > LIMITS["max_rotation_p95_deg"]):
        return ["Camera/gyro rotation residual exceeds RMS or P95 limit"]
    return []


def fit(takes: tuple[Prepared, Prepared]) -> tuple[dict, dict]:
    a, b = takes
    combined, gates = profile([a, b])
    individual = []
    for i, take in enumerate(takes, start=1):
        estimate, failures = profile([take])
        metrics = statistics(residuals(take, OFFSETS_NS.index(combined["offset_ns"]), np.array(combined["R_CI"])))
        gates.extend(f"Estimate {i}: {reason}" for reason in failures + residual_gates(metrics))
        individual.append({"estimate": estimate, "joint_parameter_residual": metrics, "excitation": take.excitation})
    first, second = (row["estimate"] for row in individual)
    repeat_r = float(np.degrees(rotation_angle(np.asarray(first["R_CI"]) @ np.asarray(second["R_CI"]).T)))
    repeat_t = abs(first["offset_ns"] - second["offset_ns"])
    if repeat_r > LIMITS["max_repeat_rotation_deg"] or repeat_t > LIMITS["max_repeat_offset_ns"]:
        gates.append("Independent estimates exceed rotation or offset repeatability limits")
    return {"R_CI": combined["R_CI"], "offset_ns": combined["offset_ns"]}, {
        "joint": combined, "takes": individual, "repeat_rotation_deg": repeat_r, "repeat_offset_ns": repeat_t,
        "failed_gates": gates,
    }


def validate(take: Prepared, R_CI: F64, offset_ns: int) -> dict:
    metrics = statistics(residuals(take, OFFSETS_NS.index(offset_ns), R_CI))
    timing, gates = profile([take], fixed_R=R_CI)
    difference = abs(timing["offset_ns"] - offset_ns)
    if difference > LIMITS["max_repeat_offset_ns"]:
        gates.append("Independent timing diagnostic differs from frozen offset")
    return {"frozen_residual": metrics, "timing_diagnostic": timing, "offset_difference_ns": difference,
            "excitation": take.excitation, "failed_gates": gates + residual_gates(metrics)}
