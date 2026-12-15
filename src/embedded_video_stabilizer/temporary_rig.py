"""Experimental temporary-rig roll capture, fit and offline comparison."""

import argparse
from bisect import bisect_left, bisect_right
from contextlib import ExitStack
import csv
from dataclasses import dataclass
from itertools import pairwise, zip_longest
import os
from pathlib import Path
import signal
import subprocess
from threading import Event
from time import monotonic
from uuid import uuid4

import cv2
import numpy as np

from embedded_video_stabilizer.capture import CameraSource, boottime_ns
from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.imu import IMU_GAP_NS, GyroBias, GyroSample, GyroSeries
from embedded_video_stabilizer.imu.live_capture import logged_imu, startup_bias
from embedded_video_stabilizer.recording import (
    decode_video, frame_pts_ns, read_json, rows, software_writer, staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import integrate_gyro, to_rotation_matrix
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, warp_cpu
from embedded_video_stabilizer.sync import ClockAlignment, ClockDomain, TimestampQuality, ordered_ns

SIZE = (960, 540)
FPS = 30
SECONDS = 20
FRAME_GAP_NS = 50_000_000
OFFSET_RANGE_NS = 200_000_000
OFFSET_STEP_NS = 1_000_000
MIN_COVERAGE_FRACTION = 0.70
LABEL = "experimental_temporary_rig_roll_only"
CAM_HEADER = ("frame_id", "sequence", "sensor_ns", "exposure_us", "observed_ns", "container_pts_ns", "status", "scaler_crop")


def preflight(rotate: int) -> dict:
    from smbus2 import SMBus

    with SMBus(1) as bus:
        who = bus.read_byte_data(0x68, 0x75)
    if who != 0x68:
        raise RuntimeError(f"Unexpected MPU6050 WHO_AM_I 0x{who:02x}")
    with CameraSource(SIZE, fps=FPS, capacity=24, rotate_180=rotate == 180,
                      observe=lambda *_args: None, limit_frames=15) as camera:
        observed = [frame.sensor_timestamp_ns for frame in camera.frames()]
        ordered_ns(observed, max_gap_ns=FRAME_GAP_NS)
        if len(observed) != 15 or camera.dropped:
            raise RuntimeError("Incomplete camera preflight")
        ports = {p.parent.name: p.read_text().strip() for p in Path("/sys/class/drm").glob("card*-HDMI-A-*/status")}
        return {"imu_who_am_i": f"0x{who:02x}", "frames": len(observed),
                "camera": camera.configuration, "hdmi_connectors": ports}


def capture(target: Path, purpose: str, rotate: int) -> None:
    stop = Event()
    signal.signal(signal.SIGINT, lambda *_args: stop.set())
    config = load_config(Path("configs/default.toml"), Path("configs/540p.toml"), Path("configs/imu-mpu6050.toml"))
    target.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        handle = stack.enter_context((target / "frames.csv").open("x", newline=""))
        writer = csv.writer(handle)
        writer.writerow(CAM_HEADER)

        def record(frame, status):
            writer.writerow((frame.frame_id, frame.camera_sequence, frame.sensor_timestamp_ns, frame.exposure_us,
                             frame.host_observation_ns, frame_pts_ns(frame.frame_id, FPS), status, frame.scaler_crop))

        imu = stack.enter_context(logged_imu(target, config["imu"], timing=False, batch=True))
        print("CUE BIAS_STATIONARY", flush=True)
        bias = startup_bias(imu, stop, purpose)
        if bias is None:
            raise RuntimeError("Stationary startup interrupted")
        encoder = stack.enter_context(HardwareEncoder(target / "raw.mp4", SIZE, fps=FPS,
                                                      bitrate=config["encode"]["bitrate_bps"]))
        camera = stack.enter_context(CameraSource(SIZE, fps=FPS, capacity=24, rotate_180=rotate == 180,
                                                 observe=record, limit_frames=SECONDS*FPS))
        count = 0
        cues = {0: "START_STATIONARY", 4*FPS: "BEGIN_GENTLE_ROLL", 16*FPS: "STOP_MOTION"}
        for frame in camera.frames():
            if stop.is_set():
                raise RuntimeError("Capture interrupted")
            if frame.frame_id != count:
                raise RuntimeError("Camera frame order or queue loss")
            if count in cues:
                print(f"CUE {cues[count]}", flush=True)
            imu.drain_pending()
            if imu.error is not None:
                raise RuntimeError("IMU acquisition failed") from imu.error
            encoder.submit(frame.pixels)
            count += 1
        # Leave IMU coverage beyond the last exposure for either sign of the offset.
        deadline = monotonic() + 0.35
        while monotonic() < deadline:
            imu.get()
        print("CUE CAPTURE_FINISHED", flush=True)
        if count != SECONDS*FPS or camera.captured != count or camera.dropped:
            raise RuntimeError("Incomplete 20-second camera capture")
    stream = verify_video(target / "raw.mp4", size=SIZE, fps=FPS, frames=count)
    write_json(target / "capture.json", {
        "status": LABEL, "purpose": purpose, "session": str(uuid4()), "size": list(SIZE), "fps": FPS,
        "frames": count, "rotate_degrees": rotate, "camera": camera.configuration, "bias": bias,
        "imu_logged": imu.captured, "imu_queue_dropped": imu.dropped, "stream": stream,
        "camera_timestamp": "libcamera SensorTimestamp (CLOCK_BOOTTIME)",
        "imu_timestamp": "MPU6050 data-ready host observation (CLOCK_BOOTTIME)",
    })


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


def read_take(path: Path, purpose: str) -> Take:
    meta = read_json(path / "capture.json")
    if (meta["status"] != LABEL or meta["purpose"] != purpose or meta["size"] != list(SIZE)
            or meta["fps"] != FPS or meta["frames"] != SECONDS*FPS):
        raise ValueError(f"Expected an independent 20-second {purpose} take at 540p30")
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


def estimate_roll(take: Take, angles: np.ndarray) -> dict:
    left, right, a, b = covered_section(take, OFFSET_RANGE_NS, 0)
    times = np.array(take.frame_times[left:right], dtype=np.int64)
    x = (np.array(take.imu_times[a:b], dtype=np.int64)-times[0])*1e-9
    y = (times-times[0])*1e-9
    rates = take.rates[a:b] - take.bias
    _, singular, axes = np.linalg.svd(rates, full_matrices=False)
    dominance = singular[0]**2 / max(1e-30, singular @ singular)
    if dominance < 0.80 or float(np.max(np.abs(rates @ axes[0]))) < np.deg2rad(4):
        raise ValueError("Gyro recordings lack a dominant, informative roll axis")
    image_rate = -angles[left+1:right] / np.diff(y)
    valid = np.isfinite(image_rate)
    if valid.mean() < 0.75 or np.std(image_rate[valid]) < np.deg2rad(2):
        raise ValueError("Insufficient textured, informative image rotation")
    axis = axes[0]
    r = rates @ axis
    # Integrate the observed scalar rate on the native grid, then compare the predicted
    # angular change across each camera frame interval.
    accumulated = np.r_[0.0, np.cumsum(np.diff(x)*(r[:-1]+r[1:])*0.5)]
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
    absolute = np.abs(scores)
    best = int(np.argmax(absolute))
    quality = float(absolute[best])
    if best == 0 or best == len(scores)-1 or quality < 0.75:
        raise ValueError(f"Roll time fit is weak or outside search range (correlation {quality:.3f})")
    distant = np.abs(candidates-candidates[best]) >= 75_000_000
    if quality-float(absolute[distant].max()) < 0.012:
        raise ValueError("Roll time fit is ambiguous over offsets separated by at least 75 ms")
    near = candidates[absolute >= quality-0.005]
    return {"status": LABEL, "source_session": take.metadata["session"],
            "axis_in_imu": (axis*np.sign(scores[best])).tolist(), "offset_ns": int(candidates[best]),
            "offset_near_peak_range_ns": [int(near[0]), int(near[-1])],
            "signed_correlation_before_axis_orientation": scores[best], "gyro_energy_on_axis_fraction": float(dominance),
            "fit_frame_range": [left, right-1], "image_pair_count": int(np.count_nonzero(valid)),
            "camera_signature": camera_signature(take)}


def camera_signature(take: Take) -> dict:
    return {"rotation": take.metadata["rotate_degrees"], "size": list(SIZE),
            "main": take.metadata["camera"]["main"], "sensor": take.metadata["camera"]["sensor"],
            "scaler_crop": next(rows(take.path / "frames.csv"))["scaler_crop"]}


def fit(path: Path, output: Path) -> None:
    take = read_take(path, "calibration")
    observations = np.asarray(list(motion_stream(decode_video(path / "raw.mp4", FPS, SIZE))))
    if len(observations) != len(take.frame_times):
        raise ValueError("Decoded calibration frame count mismatch")
    result = estimate_roll(take, observations[:, 0])
    write_json(output, result)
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
    smoother = OrientationSmoother(lookahead_frames=15, strength=0.85, queue_capacity=24)
    return [result for pose in poses.quaternions if (result := smoother.push(pose)) is not None] + list(smoother.drain())


def evaluate(path: Path, calibration: Path, target: Path) -> dict:
    take = read_take(path, "evaluation")
    provisional = read_json(calibration)
    if (provisional["status"] != LABEL or provisional["source_session"] == take.metadata["session"]
            or provisional["camera_signature"] != camera_signature(take)
            or type(provisional["offset_ns"]) is not int or abs(provisional["offset_ns"]) > OFFSET_RANGE_NS):
        raise ValueError("Evaluation requires a separate compatible roll take and a bounded provisional fit")
    left, right, a, b = covered_section(take, 0, provisional["offset_ns"])
    smooth = stabilized_poses(take, provisional, left, right, a, b)
    zoom = center_zoom(SIZE, 1.15)
    identity = WarpRequest(SIZE, zoom)
    center = np.eye(3)
    center[:2, 2] = (np.asarray(SIZE)-1)/2
    inverse_center = np.linalg.inv(center)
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
                rotation = to_rotation_matrix(pose.smoothed) @ to_rotation_matrix(pose.measured).T
                request = WarpRequest(SIZE, zoom @ center @ rotation @ inverse_center)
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
        common = np.isfinite(measured[0][:, 0]) & np.isfinite(measured[1][:, 0])
        if common.sum() < 0.75*(frame_count-1):
            raise ValueError("Insufficient common visual feature coverage for evaluation")
        rotation = [float(np.rad2deg(np.sqrt(np.mean(signal[common, 0]**2)))) for signal in measured]
        displacement = [float(np.sqrt(np.mean(signal[common, 1]**2))) for signal in measured]
        invalid = [row[-1] for row in ledger]
        gain = 1-rotation[1]/rotation[0] if rotation[0] > 0 else 0.0
        result = {
            "status": LABEL, "acceptance": "PASS" if rotation[0] >= 0.08 and gain >= 0.15 and max(invalid) <= 0.05 else "FAIL",
            "evaluation_session": take.metadata["session"], "provisional_calibration": provisional,
            "input_frames": len(take.frame_times), "decoded_pairs_and_comparison": frame_count, "source_frame_range": [left, right-1],
            "excluded_outside_continuous_imu_section": len(take.frame_times)-frame_count,
            "recorded_imu_sections": len(take.sections), "max_used_imu_interval_ns": max(np.diff(take.imu_times[a:b]).tolist()),
            "camera_frame_rate_from_timestamps": FPS*(len(take.frame_times)-1)/(FPS*(take.frame_times[-1]-take.frame_times[0])*1e-9),
            "visual_pairs": int(common.sum()), "image_rotation_rms_deg_per_frame_raw_stabilized": rotation,
            "feature_displacement_rms_px_raw_stabilized": displacement, "rotation_reduction_fraction": gain,
            "crop_zoom_both": 1.15, "invalid_fraction_mean": float(np.mean(invalid)), "invalid_fraction_max": max(invalid),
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
        item.add_argument("--rotate", type=int, choices=(0, 180), default=180)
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
    if args.command == "preflight":
        print(preflight(args.rotate))
    elif args.command == "capture":
        capture(args.path, args.purpose, args.rotate)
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
