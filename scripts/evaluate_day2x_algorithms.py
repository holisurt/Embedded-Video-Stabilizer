#!/usr/bin/env python3
"""Analytic SO(3) replay, image checks, and bounded smoothing parameter screening."""

import argparse
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from time import perf_counter

import cv2
import numpy as np

from embedded_video_stabilizer.calibration import Calibration, CalibrationProvenance
from embedded_video_stabilizer.evaluation import _jitter_deg_s, _marker_center
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.imu import GyroBias, GyroSample, GyroSeries
from embedded_video_stabilizer.recording import frame_pts_ns, write_json
from embedded_video_stabilizer.stab.orientation import integrate_gyro, to_rotation_matrix
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.stab.warp import center_zoom, rotation_warp, warp_cpu
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, TimestampQuality
from embedded_video_stabilizer.synthetic import _textured_scene

FPS = 30
BIAS = GyroBias((0.041, -0.024, 0.013), "injected analytical IMU bias")
EXTRINSIC = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], dtype=float)
SIZE = (192, 108)
REFERENCE = (15, 0.5, 1.15)
SHORTLIST = {"low_latency": (5, 0.5, 1.10), "balanced": REFERENCE, "maximum_stability": (30, 0.75, 1.20)}


@dataclass(frozen=True)
class Case:
    name: str
    amplitudes_deg: tuple[float, float, float]
    frequencies_hz: tuple[float, float, float]
    pan_tilt: bool = False
    irregular: bool = False
    sudden: bool = False
    frames: int = 90


CASES = (
    Case("roll_1hz", (0, 0, 2), (1, 1, 1)),
    Case("roll_3hz", (0, 0, 2), (3, 3, 3)),
    Case("roll_5hz", (0, 0, 2), (5, 5, 5)),
    Case("pitch_3hz", (1.7, 0, 0), (3, 3, 3), irregular=True),
    Case("yaw_10hz", (0, 1.3, 0), (10, 10, 10)),
    Case("noncommuting", (1.1, 1.3, 1.8), (1, 3, 5), irregular=True),
    Case("pan_tilt_shake", (0.9, 1.1, 1.3), (5, 10, 3), pan_tilt=True, irregular=True, frames=150),
    Case("sudden_large", (0, 0, 21), (0, 0, 0), sudden=True),
    Case("two_frames", (0.6, 0.8, 1), (5, 3, 1), irregular=True, frames=2),
)


def axis_rotation(axis: int, angle: float) -> np.ndarray:
    matrix = np.eye(3)
    j, k = (axis+1) % 3, (axis+2) % 3
    c, s = np.cos(angle), np.sin(angle)
    matrix[j, j], matrix[k, k], matrix[j, k], matrix[k, j] = c, c, -s, s
    return matrix


def motion(case: Case, t: float, *, intentional_only: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """World→camera Rz Ry Rx and exact body rate from the derivative of this product."""
    speed = np.deg2rad([1.9, -2.7, 0] if case.pan_tilt else [0, 0, 0])
    w = 2*np.pi*np.array(case.frequencies_hz)
    amplitude = np.deg2rad(case.amplitudes_deg)
    angles, derivative = speed*t, speed.copy()
    if not intentional_only:
        angles += amplitude*np.sin(w*t)
        derivative += amplitude*w*np.cos(w*t)
        if case.sudden:
            # Smooth 21 degree transition with zero endpoint angular rates.
            a = np.clip((t-0.8)/0.14, 0, 1)
            angles[2] += amplitude[2]*a*a*(3-2*a)
            derivative[2] += amplitude[2]*6*a*(1-a)/0.14
    x, y, z = (axis_rotation(i, a) for i, a in enumerate(angles))
    # dR/dt times R^T, mapped to its axial vector, has the opposite sign
    # to the camera body rate under the documented integration convention.
    axial = z @ y[:, 0]*derivative[0] + z[:, 1]*derivative[1] + np.eye(3)[:, 2]*derivative[2]
    return z @ y @ x, -axial


def fixture(case: Case, *, size=SIZE, missing=False) -> tuple:
    width, height = size
    intrinsics = np.array([[0.86*width, 0, (width-1)/2], [0, 0.86*width, (height-1)/2], [0, 0, 1]])
    offset = -12_250_000 if case.irregular else 7_250_000
    cal = Calibration(size, intrinsics, (0.,)*5, "rectified", EXTRINSIC, BIAS, offset,
                      "synthetic", CalibrationProvenance(case.name, "analytic Euler product", "injected"), None)
    camera = ClockDomain("camera", "synthetic", case.name, 0, "frame", TimestampQuality.SYNTHETIC)
    imu = ClockDomain("imu", "synthetic", case.name, -offset, "sample", TimestampQuality.SYNTHETIC)
    frames = tuple(frame_pts_ns(i, FPS) for i in range(case.frames))
    rng = np.random.default_rng(162)
    times = [0]
    while times[-1] < frames[-1]:
        dt = int(rng.integers(4_000_000, 6_000_001)) if case.irregular else 5_000_000
        times.append(times[-1]+dt)
    if missing:
        del times[2]
    gyro = tuple(GyroSample(i, t-offset, tuple(EXTRINSIC.T @ motion(case, t/1e9)[1]
                                             + BIAS.omega_rad_s + rng.normal(0, 0.001, 3)))
                 for i,t in enumerate(times))
    series = GyroSeries(imu, gyro, 6_100_000)
    pose = integrate_gyro(series, ClockAlignment(imu, camera, offset), R_ci=cal.R_ci, bias=cal.bias)
    measured = pose.at(frames, clock=camera, max_gap_ns=34_000_000).quaternions
    truth = np.array([motion(case, t/1e9)[0] for t in frames])
    intention = np.array([motion(case, t/1e9, intentional_only=True)[0] for t in frames])
    measured_r = np.array([to_rotation_matrix(q) for q in measured])
    angle_error = np.rad2deg(np.arccos(np.clip((np.einsum("nij,nij->n", truth, measured_r)-1)/2, -1, 1)))
    return frames, cal, measured, truth, intention, float(angle_error.max())


def project(matrix: np.ndarray, point: np.ndarray) -> np.ndarray:
    mapped = matrix @ point
    return mapped[:2] / mapped[2]


def evaluate(case: Case, parameters: tuple, *, render: bool, gpu: NativeWarp | None = None) -> dict:
    frames, cal, measured, truth, intention, angular_error = fixture(case, size=gpu.size if gpu else SIZE)
    width, height = cal.image_size_px
    lookahead, strength, zoom = parameters
    capacity = max(24, lookahead+9)
    smoother = OrientationSmoother(lookahead_frames=lookahead, strength=strength, queue_capacity=capacity)
    outputs = [item for q in measured if (item := smoother.push(q)) is not None]
    outputs.extend(smoother.drain())
    assert [item.frame_id for item in outputs] == list(range(case.frames))
    inverse_k = np.linalg.inv(cal.K)
    crop = center_zoom(cal.image_size_px, zoom)
    marker = (round(0.58*width), round(0.40*height))
    scene = _textured_scene(cal.image_size_px, 812, marker) if render else None
    point = np.array([*marker, 1])
    ys, xs = np.mgrid[0:height:3, 0:width:3]
    grid = np.array([xs.ravel(), ys.ravel(), np.ones(xs.size)])
    raw_errors, processed_errors, invalid, warp_times = [], [], [], []
    angles, expected_angles = [], []
    disagreements = []
    wall = perf_counter()
    for index, item in enumerate(outputs):
        raw_warp = cal.K @ truth[index] @ inverse_k
        ideal_warp = crop @ cal.K @ intention[index] @ inverse_k
        request = rotation_warp(cal, item.measured, item.smoothed, zoom=zoom)
        expected = project(ideal_warp, point)
        angles.append(np.arctan2(np.asarray(to_rotation_matrix(item.smoothed))[0, 2],
                                np.asarray(to_rotation_matrix(item.smoothed))[2, 2]))
        expected_angles.append(np.arctan2(intention[index, 0, 2], intention[index, 2, 2]))
        if render:
            raw = cv2.warpPerspective(scene, raw_warp, cal.image_size_px, borderMode=cv2.BORDER_REFLECT_101)
            same_crop = cv2.warpPerspective(raw, crop, cal.image_size_px)
            start = perf_counter()
            processed, mask = warp_cpu(raw, request)
            if gpu is not None:
                actual, _ = gpu.process(cv2.cvtColor(raw, cv2.COLOR_BGR2BGRA), request, frame_id=index)
                disagreements.append(float(np.mean((actual[..., 3] != 0) != mask)))
                processed = actual[..., :3]
                mask = actual[..., 3] != 0
            warp_times.append((perf_counter()-start)*1e3)
            raw_point, processed_point = _marker_center(same_crop), _marker_center(processed)
            invalid.append(1-float(mask.mean()))
        else:
            raw_point = project(crop @ raw_warp, point)
            processed_point = project(request.source_to_output @ raw_warp, point)
            value = request.output_to_source @ grid
            x, y = value[:2] / value[2]
            invalid.append(float(np.mean((x < 0) | (x > width-1) | (y < 0) | (y > height-1))))
        raw_errors.append(float(np.linalg.norm(raw_point-expected)))
        processed_errors.append(float(np.linalg.norm(processed_point-expected)))
    raw_rms, processed_rms = (float(np.sqrt(np.mean(np.square(e)))) for e in (raw_errors, processed_errors))
    raw_jitter, processed_jitter = (None, None) if len(frames) < 3 else (
        _jitter_deg_s(measured, frames), _jitter_deg_s(np.array([item.smoothed for item in outputs]), frames),
    )
    slope = None
    if case.pan_tilt:
        inner = slice(lookahead or None, -lookahead or None)
        t = np.array(frames)[inner]*1e-9
        slope = [float(np.rad2deg(np.polyfit(t, angles_array[inner], 1)[0]))
                 for angles_array in (np.array(angles), np.array(expected_angles))]
    return {
        "case": case.name, "resolution": cal.image_size_px, "lookahead": lookahead, "strength": strength, "zoom": zoom,
        "frame_count": len(outputs), "lookahead_ms": lookahead*1000/FPS, "queue_capacity": capacity,
        "peak_pose_queue": smoother.peak_pending, "equivalent_peak_bgra_bytes": smoother.peak_pending*width*height*4,
        "orientation_error_max_deg": angular_error, "jitter_raw_deg_s": raw_jitter, "jitter_final_deg_s": processed_jitter,
        "jitter_reduction_pct": (100*(1-processed_jitter/raw_jitter)) if raw_jitter else None,
        "raw_marker_rms_px": raw_rms, "stabilized_marker_rms_px": processed_rms,
        "marker_reduction_pct": 100*(1-processed_rms/raw_rms) if raw_rms else None,
        "mean_invalid_fraction": float(np.mean(invalid)), "max_invalid_fraction": max(invalid),
        "fov_area_retained": 1/zoom**2, "intentional_yaw_slope_deg_s": slope,
        "warp_median_ms": float(np.median(warp_times)) if warp_times else None,
        "gpu_mask_disagreement_max": max(disagreements) if disagreements else None,
        "evaluation_wall_s": perf_counter()-wall, "rendered": render,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--library", type=Path, help="Validate profile shortlist with real V3D")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    args.output.mkdir(parents=True, exist_ok=False)
    # The sudden-motion case intentionally has less zoom to exercise invalid
    # borders. Both sides of that comparison still use the same crop.
    results = [evaluate(case, (15, 0.5, 1.05) if case.sudden else REFERENCE, render=True)
               for case in CASES]
    try:
        fixture(CASES[3], missing=True)
    except ValueError:
        missing_rejected = True
    else:
        missing_rejected = False
    gates = {"missing_sample_rejected": missing_rejected,
             "pose_accuracy": all(r["orientation_error_max_deg"] < (0.26 if r["case"] == "sudden_large" else 0.06)
                                  for r in results),
             "same_crop_marker": all(r["marker_reduction_pct"] > 25 for r in results[:7]),
             "large_motion_border_accounted": results[-2]["max_invalid_fraction"] > 0,
             "paired_short_drain": results[-1]["frame_count"] == 2}
    single_factor = (list(product((0,5,10,15,30), (0.5,), (1.15,)))
                     + list(product((15,), (0.25,0.5,0.75,1.0), (1.15,)))
                     + list(product((15,), (0.5,), (1.05,1.10,1.15,1.20,1.25))))
    keys = sorted(set(single_factor) | set(SHORTLIST.values()))
    screen = [evaluate(CASES[6], key, render=False) for key in keys]
    if args.library:
        with NativeWarp(args.library, (640, 360)) as gpu:
            shortlist = {name: evaluate(CASES[6], params, render=True, gpu=gpu)
                         for name, params in SHORTLIST.items()}
        gates["pi_shortlist_mask"] = all(r["gpu_mask_disagreement_max"] <= 0.0001 for r in shortlist.values())
    else:
        shortlist = {name: evaluate(CASES[6], params, render=True) for name, params in SHORTLIST.items()}
    report = {"gates": gates, "rendered_cases": results, "screening": screen, "shortlist": shortlist}
    write_json(args.output / "algorithm.json", report)
    print(gates)
    if not all(gates.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
