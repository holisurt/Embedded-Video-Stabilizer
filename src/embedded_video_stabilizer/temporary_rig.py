"""Experimental temporary-rig roll capture, fit and offline comparison."""

import argparse
from bisect import bisect_left, bisect_right
from contextlib import ExitStack
import csv
from dataclasses import dataclass
from itertools import pairwise, zip_longest
import json
import os
from pathlib import Path
import subprocess
from threading import Event
from time import monotonic
from typing import Callable
from uuid import uuid4

import cv2
import numpy as np

from embedded_video_stabilizer.capture import CameraFrame, CameraSource, boottime_ns
from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.imu import IMU_GAP_NS, GyroBias, GyroSample, GyroSeries
from embedded_video_stabilizer.imu.live_capture import logged_imu, startup_bias
from embedded_video_stabilizer.recording import (
    decode_video, frame_pts_ns, read_json, rows, software_writer, staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import integrate_gyro
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.stab.warp import CenteredRollWarp, WarpRequest, warp_cpu
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, TimestampQuality, ordered_ns

SIZE = (960, 540)
FPS = 30
SECONDS = 20
FRAME_GAP_NS = 50_000_000
OFFSET_RANGE_NS = 200_000_000
OFFSET_STEP_NS = 1_000_000
MIN_COVERAGE_FRACTION = 0.70
LOOKAHEAD_FRAMES = 15
SMOOTHING_STRENGTH = 0.85
CROP_ZOOM = 1.15
LABEL = "experimental_temporary_rig_roll_only"
CAM_HEADER = ("frame_id", "sequence", "sensor_ns", "exposure_us", "observed_ns", "container_pts_ns", "status", "scaler_crop")
CAM_GAIN_HEADER = ("analogue_gain", "digital_gain")


def camera_observation_row(frame: CameraFrame, status: str) -> tuple:
    return (frame.frame_id, frame.camera_sequence, frame.sensor_timestamp_ns, frame.exposure_us,
            frame.host_observation_ns, frame_pts_ns(frame.frame_id, FPS), status, frame.scaler_crop)


def preflight(rotate: int, *, observe: Callable[[CameraFrame, str], None] | None = None,
              verify_transform: bool = False) -> dict:
    from smbus2 import SMBus

    with SMBus(1) as bus:
        who = bus.read_byte_data(0x68, 0x75)
    if who != 0x68:
        raise RuntimeError(f"Unexpected MPU6050 WHO_AM_I 0x{who:02x}")
    with CameraSource(SIZE, fps=FPS, capacity=24, rotate_180=rotate == 180,
                      observe=observe if observe is not None else lambda *_args: None, limit_frames=15,
                      verify_transform=verify_transform) as camera:
        count = 0
        previous = None
        for frame in camera.frames():
            validate_camera_frame(frame, count, previous)
            count += 1
            previous = frame
        if count != 15 or camera.dropped:
            raise RuntimeError("Incomplete camera preflight")
        ports = {p.parent.name: p.read_text().strip() for p in Path("/sys/class/drm").glob("card*-HDMI-A-*/status")}
        return {"imu_who_am_i": f"0x{who:02x}", "frames": count,
                "camera": camera.configuration, "hdmi_connectors": ports}


def roll_config() -> dict:
    return load_config(Path("configs/default.toml"), Path("configs/540p.toml"), Path("configs/imu-mpu6050.toml"))


def capture_into(
    target: Path, purpose: str, rotate: int, *,
    expected_camera: dict | None = None, provenance: dict | None = None,
    native_library: Path | None = None, capture_label: str = LABEL,
    check_health: Callable[[], None] | None = None, stop: Event | None = None,
    seconds: int | None = None, cues: dict[int, str] | None = None,
    fixed_exposure_us: int | None = None, record_camera_gain: bool = False,
) -> dict:
    """Capture into a caller-owned fresh directory using the 540p camera and IMU profile."""
    seconds = SECONDS if seconds is None else seconds
    config = roll_config()
    with ExitStack() as stack:
        handle = stack.enter_context((target / "frames.csv").open("x", newline=""))
        writer = csv.writer(handle)
        writer.writerow(CAM_HEADER + CAM_GAIN_HEADER if record_camera_gain else CAM_HEADER)
        cue_file = stack.enter_context((target / "cues.csv").open("x", newline=""))
        cue_writer = csv.writer(cue_file)
        cue_writer.writerow(("cue", "terminal_boottime_ns", "frame_id", "sensor_ns"))

        def record(frame: CameraFrame, status: str) -> None:
            row = camera_observation_row(frame, status)
            writer.writerow(row + (frame.analogue_gain, frame.digital_gain) if record_camera_gain else row)

        def cue(name: str, frame: CameraFrame | None = None) -> None:
            issued_ns = boottime_ns()
            print(f"CUE {name}", flush=True)
            cue_writer.writerow((name, issued_ns, frame.frame_id if frame else "", frame.sensor_timestamp_ns if frame else ""))
            cue_file.flush()

        cue("BIAS_STATIONARY")
        imu = stack.enter_context(logged_imu(target, config["imu"], timing=False, batch=True,
                                            native_library=native_library))
        bias = startup_bias(imu, stop if stop is not None else Event(), purpose)
        if check_health is not None:
            check_health()
        if bias is None:
            raise RuntimeError("Stationary startup interrupted")
        encoder = stack.enter_context(HardwareEncoder(target / "raw.mp4", SIZE, fps=FPS,
                                                      bitrate=config["encode"]["bitrate_bps"]))
        exposure_options = {"fixed_exposure_us": fixed_exposure_us} if fixed_exposure_us is not None else {}
        camera = stack.enter_context(CameraSource(SIZE, fps=FPS, capacity=24, rotate_180=rotate == 180,
                                                 observe=record, limit_frames=seconds*FPS,
                                                 verify_transform=native_library is not None, **exposure_options))
        count = 0
        if cues is None:
            cues = {0: "START_STATIONARY", 4*FPS: "BEGIN_GENTLE_ROLL", 16*FPS: "STOP_MOTION"}
        previous = None
        signature = None
        for frame in camera.frames():
            if check_health is not None:
                check_health()
            validate_camera_frame(frame, count, previous)
            if signature is None:
                signature = stream_signature(rotate, camera.configuration, str(frame.scaler_crop))
                if expected_camera is not None and signature != expected_camera:
                    raise ValueError("Camera profile/crop differs from the confirmed orientation")
            if imu.error is not None or imu.dropped or camera.dropped:
                raise RuntimeError("Capture acquisition error or queue loss") from imu.error
            if count in cues:
                cue(cues[count], frame)
            imu.drain_pending()
            encoder.submit(frame.pixels)
            count += 1
            previous = frame
        if count != seconds*FPS or camera.captured != count or camera.dropped:
            raise RuntimeError(f"Incomplete {seconds}-second camera capture")
        # Leave IMU coverage beyond the last exposure for either sign of the offset.
        deadline = monotonic() + 0.35
        while monotonic() < deadline:
            if check_health is not None:
                check_health()
            imu.get()
        cue("CAPTURE_FINISHED")
    if imu.error is not None or imu.dropped:
        raise RuntimeError("Incomplete IMU recording") from imu.error
    stream = verify_video(target / "raw.mp4", size=SIZE, fps=FPS, frames=count)
    metadata = {
        "status": capture_label, "purpose": purpose, "session": str(uuid4()), "size": list(SIZE), "fps": FPS,
        "frames": count, "rotate_degrees": rotate, "camera": camera.configuration, "bias": bias,
        "imu_logged": imu.captured, "imu_queue_dropped": imu.dropped, "stream": stream,
        "camera_timestamp": "libcamera SensorTimestamp (CLOCK_BOOTTIME)",
        "imu_timestamp": "MPU6050 data-ready host observation (CLOCK_BOOTTIME)",
        "encoder": encoder.completion_summary(),
    }
    if provenance is not None:
        metadata["day3"] = provenance
    if native_library is not None:
        metadata["native_imu_fifo"] = {"capacity": imu.native_capacity, "peak": imu.native_peak,
                                        "overflow": imu.native_overflow}
    take = read_take(target, purpose, metadata=metadata, capture_label=capture_label, seconds=seconds)
    padding_ns = OFFSET_RANGE_NS if purpose == "calibration" else 0
    offset_ns = provenance.get("offset_ns", 0) if provenance is not None else 0
    left, right, a, b = covered_section(take, padding_ns, offset_ns)
    metadata["coverage"] = {
        "frame_id_range_inclusive": [left, right-1], "continuous_frames": right-left,
        "imu_sections": len(take.sections),
        "max_used_imu_interval_ns": max(take.imu_times[i+1]-take.imu_times[i] for i in range(a, b-1)),
    }
    write_json(target / "capture.json", metadata)
    return metadata


def capture(target: Path, purpose: str, rotate: int) -> None:
    target.mkdir(parents=True, exist_ok=False)
    capture_into(target, purpose, rotate)


def validate_camera_frame(frame: CameraFrame, expected: int, previous: CameraFrame | None) -> None:
    if (frame.frame_id != expected or frame.camera_sequence is None or frame.scaler_crop is None
            or not 0 < frame.sensor_timestamp_ns <= frame.host_observation_ns or frame.exposure_us <= 0):
        raise ValueError("Invalid camera frame ID, sequence, crop, exposure or timing")
    if previous is not None and (
        frame.camera_sequence != previous.camera_sequence + 1
        or frame.scaler_crop != previous.scaler_crop
        or not 0 < frame.sensor_timestamp_ns-previous.sensor_timestamp_ns <= FRAME_GAP_NS
    ):
        raise ValueError("Camera sequence, crop or timestamp continuity failed")


@dataclass(frozen=True)
class Take:
    path: Path
    metadata: dict
    frame_times: tuple[int, ...]
    imu_times: tuple[int, ...]
    rates: np.ndarray
    sections: tuple[tuple[int, int], ...]
    bias: np.ndarray


def imu_sections(timestamps, statuses) -> tuple[tuple[int, int], ...]:
    """Ranges [start, end) of consecutive valid source observations."""
    if len(timestamps) != len(statuses) or not timestamps:
        raise ValueError("IMU observations and statuses must be paired")
    ordered_ns(timestamps, max_gap_ns=2**63-1)
    spans = []
    start = None
    for i, (time, status) in enumerate(zip(timestamps, statuses)):
        if start is not None and (status != "queued" or time-timestamps[i-1] >= IMU_GAP_NS):
            if i-start >= 2:
                spans.append((start, i))
            start = None
        if status == "queued" and start is None:
            start = i
    if start is not None and len(timestamps)-start >= 2:
        spans.append((start, len(timestamps)))
    return tuple(spans)


def read_take(path: Path, purpose: str, *, metadata: dict | None = None, capture_label: str = LABEL,
              seconds: int | None = None) -> Take:
    seconds = SECONDS if seconds is None else seconds
    meta = read_json(path / "capture.json") if metadata is None else metadata
    if (meta["status"] != capture_label or meta["purpose"] != purpose or meta["size"] != list(SIZE)
            or meta["fps"] != FPS or meta["frames"] != seconds*FPS):
        raise ValueError(f"Expected an independent {seconds}-second {purpose} take at 540p30")
    video = list(rows(path / "frames.csv"))
    if len(video) != meta["frames"]:
        raise ValueError("Camera CSV frame count differs from the verifier")
    for i, row in enumerate(video):
        if row["status"] != "queued" or int(row["frame_id"]) != i or int(row["container_pts_ns"]) != frame_pts_ns(i, FPS):
            raise ValueError("Camera frames are missing, duplicated, or out of PTS order")
        if (int(row["observed_ns"]) < int(row["sensor_ns"]) or int(row["exposure_us"]) <= 0
                or not row["scaler_crop"] or row["scaler_crop"] != video[0]["scaler_crop"]):
            raise ValueError("Inconsistent camera timestamps, exposure or crop")
    sequence = [int(row["sequence"]) for row in video]
    if any(b-a != 1 for a, b in pairwise(sequence)):
        raise ValueError("Camera sequence gap")
    frames = ordered_ns((int(r["sensor_ns"]) for r in video), max_gap_ns=FRAME_GAP_NS)
    samples = list(rows(path / "imu.csv"))
    if (len(samples) != meta["imu_logged"] or any(int(r["sample_id"]) != i for i, r in enumerate(samples))
            or sum(r["status"] != "queued" for r in samples) != meta["imu_queue_dropped"]):
        raise ValueError("IMU CSV and acquisition counters disagree")
    times = tuple(int(r["ready_ns"]) for r in samples)
    if any(not t <= int(r["read_start_ns"]) <= int(r["read_complete_ns"]) for t, r in zip(times, samples)):
        raise ValueError("Inconsistent IMU acquisition timestamps")
    sections = imu_sections(times, [r["status"] for r in samples])
    rates = np.array([[float(r[f"g{a}_rad_s"]) for a in "xyz"] for r in samples])
    bias = np.asarray(meta["bias"]["gyro_bias_rad_s"], dtype=float)
    if bias.shape != (3,) or not np.isfinite(bias).all() or not np.isfinite(rates).all():
        raise ValueError("Non-finite IMU rates or stationary bias")
    return Take(path, meta, frames, times, rates, sections, bias)


def image_motion(first, second) -> tuple[float, float]:
    """Return image rotation (screen x/y convention) and matched displacement in 540p pixels."""
    h, w = first.shape
    margin = np.zeros_like(first)
    margin[h//8:7*h//8, w//8:7*w//8] = 255
    points = cv2.goodFeaturesToTrack(first, maxCorners=150, qualityLevel=0.01, minDistance=7, mask=margin)
    if points is None or len(points) < 12:
        return np.nan, np.nan
    forward, status, _ = cv2.calcOpticalFlowPyrLK(first, second, points, None)
    if forward is None:
        return np.nan, np.nan
    backward, reverse_status, _ = cv2.calcOpticalFlowPyrLK(second, first, forward, None)
    if backward is None:
        return np.nan, np.nan
    valid = (status.ravel() == 1) & (reverse_status.ravel() == 1)
    valid &= np.linalg.norm((backward-points).reshape(-1, 2), axis=1) < 1
    if np.count_nonzero(valid) < 12:
        return np.nan, np.nan
    source, destination = points[valid, 0], forward[valid, 0]
    fit, inliers = cv2.estimateAffinePartial2D(source, destination, ransacReprojThreshold=1.4)
    if fit is None or int(inliers.sum()) < 10 or not 0.96 <= np.linalg.norm(fit[:, 0]) <= 1.04:
        return np.nan, np.nan
    delta = destination[inliers.ravel() > 0] - source[inliers.ravel() > 0]
    return float(np.arctan2(fit[1, 0], fit[0, 0])), float(2*np.median(np.linalg.norm(delta, axis=1)))


def motion_stream(frames):
    last = None
    for frame in frames:
        gray = cv2.cvtColor(cv2.resize(frame, (SIZE[0]//2, SIZE[1]//2), interpolation=cv2.INTER_AREA),
                            cv2.COLOR_BGR2GRAY)
        yield (np.nan, np.nan) if last is None else image_motion(last, gray)
        last = gray


def covered_section(take: Take, padding_ns: int, offset_ns: int) -> tuple[int, int, int, int]:
    choices = []
    for a, b in take.sections:
        left = bisect_left(take.frame_times, take.imu_times[a]+offset_ns+padding_ns)
        right = bisect_right(take.frame_times, take.imu_times[b-1]+offset_ns-padding_ns)
        choices.append((right-left, left, right, a, b))
    if not choices:
        raise ValueError("No continuous IMU observations")
    length, left, right, a, b = max(choices)
    if length < MIN_COVERAGE_FRACTION * len(take.frame_times):
        raise ValueError(f"Only {max(0,length)}/{len(take.frame_times)} frames have a continuous supported IMU interval")
    return left, right, a, b


def signed_offset_curve(x: np.ndarray, y: np.ndarray, projected_rate: np.ndarray,
                        image_rate: np.ndarray) -> tuple[np.ndarray, list[float]]:
    """Integrate gyro on its native grid and correlate on a common camera interval."""
    valid = np.isfinite(image_rate)
    accumulated = np.r_[0.0, np.cumsum(np.diff(x)*(projected_rate[:-1]+projected_rate[1:])*0.5)]
    candidates = np.arange(-OFFSET_RANGE_NS, OFFSET_RANGE_NS+1, OFFSET_STEP_NS)
    target = image_rate[valid] - image_rate[valid].mean()
    scores = []
    for offset in candidates:
        covered = y-offset*1e-9
        if covered[0] < x[0]-1e-12 or covered[-1] > x[-1]+1e-12:
            raise ValueError("Offset search would extrapolate")
        matched = (np.diff(np.interp(covered, x, accumulated))/np.diff(y))[valid]
        matched -= matched.mean()
        denominator = np.linalg.norm(matched)*np.linalg.norm(target)
        scores.append(float(matched @ target / denominator) if denominator else 0.0)
    return candidates, scores


def estimate_roll(take: Take, angles: np.ndarray) -> dict:
    left, right, a, b = covered_section(take, OFFSET_RANGE_NS, 0)
    times = np.array(take.frame_times[left:right], dtype=np.int64)
    x = (np.array(take.imu_times[a:b], dtype=np.int64)-times[0])*1e-9
    y = (times-times[0])*1e-9
    rates = take.rates[a:b] - take.bias
    _, singular, axes = np.linalg.svd(rates, full_matrices=False)
    dominance = singular[0]**2 / max(1e-30, singular @ singular)
    peak_rate_deg_s = float(np.rad2deg(np.max(np.abs(rates @ axes[0]))))
    if dominance < 0.80 or peak_rate_deg_s < 4:
        raise ValueError(f"Gyro roll excitation failed: axis energy {dominance:.3f}, peak {peak_rate_deg_s:.3f} deg/s")
    image_rate = -angles[left+1:right] / np.diff(y)
    valid = np.isfinite(image_rate)
    image_rate_std_deg_s = float(np.rad2deg(np.std(image_rate[valid]))) if valid.any() else 0.0
    if valid.mean() < 0.75 or image_rate_std_deg_s < 2:
        raise ValueError(f"Image roll excitation failed: tracked pairs {valid.mean():.3f}, std {image_rate_std_deg_s:.3f} deg/s")
    axis = axes[0]
    candidates, scores = signed_offset_curve(x, y, rates @ axis, image_rate)
    absolute = np.abs(scores)
    best = int(np.argmax(absolute))
    quality = float(absolute[best])
    if best == 0 or best == len(scores)-1 or quality < 0.75:
        raise ValueError(f"Roll time fit is weak or outside search range (correlation {quality:.3f})")
    distant = np.abs(candidates-candidates[best]) >= 75_000_000
    separation = quality-float(absolute[distant].max())
    if separation < 0.012:
        raise ValueError("Roll time fit is ambiguous over offsets separated by at least 75 ms")
    near = candidates[absolute >= quality-0.005]
    return {"status": LABEL, "source_session": take.metadata["session"],
            "axis_in_imu": (axis*np.sign(scores[best])).tolist(), "offset_ns": int(candidates[best]),
            "offset_near_peak_range_ns": [int(near[0]), int(near[-1])],
            "signed_correlation_before_axis_orientation": scores[best], "correlation_peak_separation": separation,
            "gyro_energy_on_axis_fraction": float(dominance), "gyro_projected_peak_deg_s": peak_rate_deg_s,
            "image_rate_std_deg_s": image_rate_std_deg_s, "tracked_pair_fraction": float(valid.mean()),
            "fit_frame_range": [left, right-1], "image_pair_count": int(np.count_nonzero(valid)),
            "camera_signature": camera_signature(take)}


def stream_signature(rotate: int, configuration: dict, scaler_crop: str) -> dict:
    return json.loads(json.dumps({"rotation": rotate, "size": list(SIZE), "main": configuration["main"],
                                  "sensor": configuration["sensor"], "scaler_crop": scaler_crop}))


def camera_signature(take: Take) -> dict:
    return stream_signature(take.metadata["rotate_degrees"], take.metadata["camera"],
                            next(rows(take.path / "frames.csv"))["scaler_crop"])


def fit_roll(take: Take) -> dict:
    observations = np.asarray(list(motion_stream(decode_video(take.path / "raw.mp4", FPS, SIZE))))
    if len(observations) != len(take.frame_times):
        raise ValueError("Decoded calibration frame count mismatch")
    return estimate_roll(take, observations[:, 0])


def fit(path: Path, output: Path) -> None:
    result = fit_roll(read_take(path, "calibration"))
    with output.open("x", encoding="utf-8") as handle:
        json.dump(result, handle, indent=2, allow_nan=False)
        handle.write("\n")
    print(result, flush=True)


def stabilized_poses(take, fit_result, left, right, a, b):
    session = take.metadata["session"]
    imu = ClockDomain("imu", "boottime", session, take.imu_times[a], "host data-ready", TimestampQuality.HOST_POLL)
    camera = ClockDomain("camera", "boottime", session, take.frame_times[left], "SensorTimestamp", TimestampQuality.SENSOR)
    axis = np.asarray(fit_result["axis_in_imu"], dtype=float)
    if axis.shape != (3,) or not np.isfinite(axis).all() or not np.isclose(np.linalg.norm(axis), 1):
        raise ValueError("Invalid provisional optical axis")
    samples = tuple(GyroSample(i, t, (0., 0., float(rate @ axis)))
                    for i, (t, rate) in enumerate(zip(take.imu_times[a:b], take.rates[a:b])))
    trajectory = integrate_gyro(GyroSeries(imu, samples, IMU_GAP_NS-1),
                                ClockAlignment(imu, camera, fit_result["offset_ns"]), R_ci=np.eye(3),
                                bias=GyroBias((0., 0., float(take.bias @ axis)), "evaluation startup stationary bias"))
    poses = trajectory.at(take.frame_times[left:right], clock=camera, max_gap_ns=FRAME_GAP_NS)
    smoother = OrientationSmoother(lookahead_frames=LOOKAHEAD_FRAMES, strength=SMOOTHING_STRENGTH, queue_capacity=24)
    return [result for pose in poses.quaternions if (result := smoother.push(pose)) is not None] + list(smoother.drain())


def visual_quality(measured: list[np.ndarray], invalid: list[float]) -> dict:
    """Apply the Phase 3A comparison gates to matched visual observations."""
    frame_count = len(invalid)
    common = np.isfinite(measured[0][:, 0]) & np.isfinite(measured[1][:, 0])
    rotation = [float(np.rad2deg(np.sqrt(np.mean(signal[common, 0]**2)))) for signal in measured] if common.any() else None
    displacement = [float(np.sqrt(np.mean(signal[common, 1]**2))) for signal in measured] if common.any() else None
    gain = 1-rotation[1]/rotation[0] if rotation and rotation[0] > 0 else 0.0
    failed = []
    if common.sum() < 0.75*(frame_count-1):
        failed.append("common visual feature pairs below 75%")
    if rotation is None or rotation[0] < 0.08:
        failed.append("raw image rotation RMS below 0.08 deg/frame or unavailable")
    if gain < 0.15:
        failed.append("image rotation RMS reduction below 15%")
    if max(invalid) > 0.05:
        failed.append("invalid output area above 5%")
    return {
        "acceptance": "FAIL" if failed else "PASS", "failed_gates": failed,
        "visual_pairs": int(common.sum()), "image_rotation_rms_deg_per_frame_raw_stabilized": rotation,
        "feature_displacement_rms_px_raw_stabilized": displacement, "rotation_reduction_fraction": gain,
        "invalid_fraction_mean": float(np.mean(invalid)), "invalid_fraction_max": max(invalid),
    }


def evaluate(path: Path, calibration: Path, target: Path) -> dict:
    take = read_take(path, "evaluation")
    provisional = read_json(calibration)
    if (provisional["status"] != LABEL or provisional["source_session"] == take.metadata["session"]
            or provisional["camera_signature"] != camera_signature(take)
            or type(provisional["offset_ns"]) is not int or abs(provisional["offset_ns"]) > OFFSET_RANGE_NS):
        raise ValueError("Evaluation requires a separate compatible roll take and a bounded provisional fit")
    left, right, a, b = covered_section(take, 0, provisional["offset_ns"])
    smooth = stabilized_poses(take, provisional, left, right, a, b)
    geometry = CenteredRollWarp(SIZE, CROP_ZOOM)
    identity = WarpRequest(SIZE, geometry.zoom)
    frame_count = 0
    ledger = []
    with staged_directory(target) as stage:
        with software_writer(stage / "raw_same_crop.mp4", FPS, SIZE) as raw, \
             software_writer(stage / "stabilized.mp4", FPS, SIZE) as stabilized, \
             software_writer(stage / "comparison.mp4", FPS, (2*SIZE[0], SIZE[1])) as comparison:
            for i, (frame, time_ns) in enumerate(zip_longest(
                decode_video(path / "raw.mp4", FPS, SIZE), take.frame_times,
            )):
                if frame is None or time_ns is None:
                    raise ValueError("Decoded evaluation frame count mismatch")
                if not left <= i < right:
                    continue
                pose = smooth[i-left]
                request = geometry.request(pose.measured, pose.smoothed)
                before, _ = warp_cpu(frame, identity)
                after, mask = warp_cpu(frame, request)
                raw.write(before)
                stabilized.write(after)
                panel = np.concatenate((before, after), axis=1)
                for x, text in ((0, "RAW - SAME CROP"), (SIZE[0], "EXPERIMENTAL - ROLL ONLY")):
                    cv2.rectangle(panel, (x, 0), (x+SIZE[0]-1, 34), (20, 20, 20), -1)
                    cv2.putText(panel, text, (x+12, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 1)
                comparison.write(panel)
                ledger.append((i, time_ns, frame_pts_ns(frame_count, FPS), float((~mask).mean())))
                frame_count += 1
        if frame_count != right-left:
            raise ValueError("Missing output frame")
        measured = [np.asarray(list(motion_stream(decode_video(stage / name, FPS, SIZE))))
                    for name in ("raw_same_crop.mp4", "stabilized.mp4")]
        if any(len(signal) != frame_count for signal in measured) or sum(
            1 for _ in decode_video(stage / "comparison.mp4", FPS, (2*SIZE[0], SIZE[1]))
        ) != frame_count:
            raise ValueError("Encoded output frame count differs from the emitted frame ledger")
        quality = visual_quality(measured, [row[-1] for row in ledger])
        result = {
            "status": LABEL, **quality,
            "evaluation_session": take.metadata["session"], "provisional_calibration": provisional,
            "input_frames": len(take.frame_times), "decoded_pairs_and_comparison": frame_count, "source_frame_range": [left, right-1],
            "excluded_outside_continuous_imu_section": len(take.frame_times)-frame_count,
            "recorded_imu_sections": len(take.sections), "max_used_imu_interval_ns": max(np.diff(take.imu_times[a:b]).tolist()),
            "camera_frame_rate_from_timestamps": FPS*(len(take.frame_times)-1)/(FPS*(take.frame_times[-1]-take.frame_times[0])*1e-9),
            "lookahead_frames": LOOKAHEAD_FRAMES, "smoothing_strength": SMOOTHING_STRENGTH,
        }
        write_rows(stage / "frames.csv", ("source_frame_id", "sensor_ns", "output_pts_ns", "invalid_fraction"), ledger)
        write_json(stage / "metrics.json", result)
    return result


def play(path: Path, *, device_index: int | None) -> None:
    env = dict(os.environ)
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        env["SDL_VIDEODRIVER"] = "kmsdrm"
        if device_index is not None:
            env["SDL_KMSDRM_DEVICE_INDEX"] = str(device_index)
    subprocess.run(["ffplay", "-loglevel", "warning", "-autoexit", "-fs", "-an",
                    str(path / "comparison.mp4")], env=env, check=True, timeout=40)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    probe = commands.add_parser("preflight")
    acquire = commands.add_parser("capture")
    for item in (probe, acquire):
        item.add_argument("--rotate", type=int, choices=(0, 180), required=True)
    acquire.add_argument("purpose", choices=("calibration", "evaluation"))
    acquire.add_argument("path", type=Path)
    calibrate = commands.add_parser("fit")
    calibrate.add_argument("path", type=Path)
    calibrate.add_argument("output", type=Path)
    check = commands.add_parser("evaluate")
    check.add_argument("path", type=Path)
    check.add_argument("provisional", type=Path)
    check.add_argument("output", type=Path)
    display = commands.add_parser("play")
    display.add_argument("path", type=Path)
    display.add_argument("--device-index", type=int)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    if args.command in ("preflight", "capture"):
        from embedded_video_stabilizer.day3 import Blocked, CAPTURE_PHASES, require_ready

        try:
            if args.command == "preflight":
                require_ready("Probe the historical temporary-rig camera and IMU.", "About 1–5 seconds.",
                              "Hold stationary throughout the 15-frame probe. No motion phase.")
                print(preflight(args.rotate), flush=True)
            else:
                require_ready(f"Record historical temporary-rig {args.purpose} evidence.",
                              "About 23 seconds, followed by verification.", CAPTURE_PHASES)
                capture(args.path, args.purpose, args.rotate)
        except (Blocked, FileExistsError, ModuleNotFoundError, PermissionError) as error:
            parser.exit(2, f"BLOCKED {error}\n")
        except (KeyboardInterrupt, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            parser.exit(1, f"FAIL {error or 'Capture interrupted'}\n")
        print("PASS temporary-rig acquisition", flush=True)
    elif args.command == "fit":
        fit(args.path, args.output)
    elif args.command == "evaluate":
        result = evaluate(args.path, args.provisional, args.output)
        print(result, flush=True)
        if result["acceptance"] != "PASS":
            parser.exit(1)
    else:
        play(args.path, device_index=args.device_index)


if __name__ == "__main__":
    main()
