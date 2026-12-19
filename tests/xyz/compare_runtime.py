#!/usr/bin/env python3
"""Host validation and benchmark harness for the standalone XYZ runtime.

Uses the released hybrid pose code directly. Neither binary needs this harness.
Run with PYTHONPATH=src:. from the repository root.
"""

import argparse
import ast
from contextlib import ExitStack
import csv
import json
from pathlib import Path
import resource
import socket
import subprocess
import threading
from collections import deque
from time import CLOCK_BOOTTIME, clock_gettime_ns, sleep
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer.c03 import Rectifier
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.roll_stream import RollFrame
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.encode.i420 import I420Converter
from scripts import day3c_headless, experimental_xyz as baseline


WIDTH, HEIGHT, FPS = 960, 540, 30
SIZE = (WIDTH, HEIGHT)
FRAME_BYTES = WIDTH * HEIGHT * 4
MASK_BYTES = WIDTH * HEIGHT
HEADER = ("frame_id sensor_ns observed_ns status reason phase output_index lookahead_sensor_ns "
          "lookahead_observed_ns arrival_ns latest_arrival_ns associated_ns ready_ns render_start_ns "
          "submitted_ns input_queue_ns pose_ns rectify_ns warp_ns upload_ns draw_ns readback_ns compose_ns "
          "i420_ns pipe_ns valid_pixels qw qx qy qz sw sx sy sz h00 h01 h02 h10 h11 h12 h20 h21 h22").split()


def now():
    return clock_gettime_ns(CLOCK_BOOTTIME)


def rows(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def fixture(out, profile):
    """Generate constant-axis regions, noncommuting XYZ and deliberately unsupported frames."""
    out.mkdir()
    rci = np.asarray(profile["R_CI"])
    bias = np.array([0.03, -0.04, 0.005])
    epoch = 10_000_000_000
    offset = profile["offset_ns"]
    cases = ["stationary", "roll", "pitch", "yaw", "xyz", "high_xyz"]
    frames = 180
    end = epoch + ((frames - 1) * 1_000_000_000 // FPS)
    subprocess.run([
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-f", "lavfi",
        "-i", "testsrc2=size=960x540:rate=30", "-frames:v", str(frames),
        "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-crf", "17", str(out / "raw.mp4"),
    ], check=True)
    with (out / "frames.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("frame_id", "sensor_ns", "observed_ns", "status", "case"))
        for i in range(frames):
            sensor = epoch + i * 1_000_000_000 // FPS
            writer.writerow((i, sensor, sensor + 28_000_000, "queued", cases[i // 30]))
    with (out / "imu.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(("sample_id", "ready_ns", "read_start_ns", "read_complete_ns",
                         "gx_rad_s", "gy_rad_s", "gz_rad_s", "status"))
        # The first frame precedes support and the last is beyond the IMU tail.
        for i, mapped in enumerate(range(epoch + 1_000_000, end - 10_000_000, 5_000_000)):
            time = (mapped - epoch) / 1e9
            if 4.089 <= time <= 4.112:
                continue
            index = min(int(time), 5)
            phase = time - index
            direction = (
                [0, 0, 0], [0, 0, 0.7], [0.8, 0, 0], [0, -0.9, 0],
                [0.55*np.sin(3*phase), 0.4*np.cos(5*phase), -0.9*phase],
                [2.4*np.sin(11*phase), 2.1*np.cos(7*phase), 3.0*np.sin(5*phase)],
            )[index]
            rate = rci.T @ direction + bias
            start = mapped - offset
            writer.writerow((i, start, start + 200, start + 4_000_000, *rate,
                             "invalid" if 4.331 <= time <= 4.336 else "queued"))
    write_json(out / "capture.json", {"fixture": "synthetic", "bias": {"gyro_bias_rad_s": bias.tolist()}})


def decoder_command(video):
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "2",
            "-i", str(video), "-map", "0:v:0", "-an", "-fps_mode", "passthrough", "-filter_threads", "2",
            "-threads", "2", "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"]


def encoder_command(video, hardware):
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose", "-n",
               "-stats_period", "0.5", "-progress", "pipe:1", "-f", "rawvideo", "-pixel_format", "yuv420p",
               "-video_size", "960x540", "-framerate", "30", "-i", "pipe:0", "-an",
               "-c:v", "h264_v4l2m2m" if hardware else "libx264"]
    if hardware:
        command += ["-num_output_buffers", "8", "-num_capture_buffers", "8", "-b:v", "2000000"]
    else:
        command += ["-threads", "2", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "20"]
    return command + ["-pix_fmt", "yuv420p", "-g", "30", "-bf", "0",
                      "-map", "0:v:0", "-movflags", "+faststart", str(video)]


class RenderQueue:
    """Use the baseline 33-entry render lane with replay backpressure."""
    def __init__(self):
        self.entries = deque()
        self.changed = threading.Condition()
        self.finished = False
        self.error = None
        self.peak = 0
        self.ready = False

    def put(self, row):
        with self.changed:
            self.changed.wait_for(lambda: len(self.entries) < 33 or self.error)
            if self.error:
                raise self.error
            self.entries.append(row)
            self.peak = max(self.peak, len(self.entries))
            self.changed.notify_all()

    def get(self):
        with self.changed:
            self.changed.wait_for(lambda: self.entries or self.finished)
            if not self.entries:
                return None
            row = self.entries.popleft()
            self.changed.notify_all()
            return row


def python_replay(args):
    """Run the baseline Python/C++ components with the same replay boundaries as the C++ binary."""
    cv2.setNumThreads(2)
    profile = json.loads(args.profile.read_text())
    intrinsics = baseline.c02.accepted_intrinsics(args.c01)
    bias = json.loads((args.capture / "capture.json").read_text())["bias"]
    bias.setdefault("provenance", "synthetic known bias")
    profile.setdefault("offset_ns", baseline.OFFSET_NS)
    baseline.ZOOM = profile["zoom"]
    baseline.LOOKAHEAD = profile["lookahead"]
    baseline.STRENGTH = profile["strength"]
    rectifier = Rectifier(baseline.experimental_calibration(profile, intrinsics, bias))
    upload = day3c_headless.UploadRectifier(rectifier)
    backend = None if args.backend == "cpu" else NativeWarp(args.library, SIZE, require_v3d=args.backend == "v3d")
    iy, ix = np.nonzero(rectifier.support == 0)
    border = int(np.minimum.reduce([ix, iy, WIDTH-1-ix, HEIGHT-1-iy]).max())+2 if len(ix) else 0
    corners = np.array([[0., 0., 1.], [WIDTH-1., 0., 1.], [0., HEIGHT-1., 1.], [WIDTH-1., HEIGHT-1., 1.]])

    def safe_support(inverse):
        points = corners @ inverse.T
        if not (np.all(points[:, 2] > 1e-9) or np.all(points[:, 2] < -1e-9)):
            return False
        coords = points[:, :2] / points[:, 2:]
        return bool(np.all(coords >= border) and np.all(coords <= np.asarray(SIZE)-1-border))

    converter = I420Converter(SIZE, args.i420)
    args.output.mkdir()
    queue = RenderQueue()
    metrics = {"submitted_frames": 0, "invalid_frames": 0, "dropped_frames": 0, "decode_wall_ns": 0,
               "imu_dispatch_ns": 0, "renderer": "OpenCV CPU",
               "lookahead_frames": profile["lookahead"]}
    phase = "stream"
    # Per-frame timing stays outside the baseline class itself.
    detail = {}
    observed_to_arrival = {}

    def render():
        try:
            with ExitStack() as stack:
                if backend:
                    stack.enter_context(backend)
                    metrics["renderer"] = backend.renderer
                ledger = csv.DictWriter(stack.enter_context((args.output / "frames.csv").open("w", newline="")), HEADER)
                ledger.writeheader()
                child = stack.enter_context(subprocess.Popen(
                    encoder_command(args.output / "stabilized.mp4", args.encoder == "hardware"),
                    stdin=subprocess.PIPE,
                    stdout=stack.enter_context((args.output / "encoder-progress.txt").open("wb")),
                    stderr=stack.enter_context((args.output / "encoder.log").open("wb"))))
                pixels_out = mask_out = None
                if args.dump:
                    pixels_out = stack.enter_context((args.output / "preencode.bgra").open("wb"))
                    mask_out = stack.enter_context((args.output / "valid.mask").open("wb"))
                canvas = np.empty((HEIGHT, WIDTH, 4), dtype=np.uint8)
                masked = np.empty_like(canvas)
                gpu_mask = np.empty((HEIGHT, WIDTH), dtype=np.uint8)
                with queue.changed:
                    queue.ready = True
                    queue.changed.notify_all()
                while (item := queue.get()) is not None:
                    decision, row = item
                    begin = now()
                    row["render_start_ns"] = begin
                    if row["status"] != "stabilized":
                        key = "invalid_frames" if row["status"] == "invalid" else "dropped_frames"
                        metrics[key] += 1
                        ledger.writerow(row)
                        continue
                    frame = decision.frame
                    request = decision.request
                    if backend:
                        pixels, timing = backend.process(frame.warp_pixels, request, frame_id=frame.frame_id)
                        mask = cv2.extractChannel(pixels, 3, dst=gpu_mask)
                        if not safe_support(request.output_to_source):
                            mask = cv2.bitwise_and(mask, day3c_headless.rectification_support(rectifier, request), dst=mask)
                            masked.fill(0)
                            pixels = cv2.copyTo(pixels, mask, masked)
                        row.update(upload_ns=timing.upload_submit_ns, draw_ns=timing.draw_submit_ns,
                                   readback_ns=timing.readback_ns)
                        count = cv2.countNonZero(mask)
                    else:
                        # C03 CPU reference normally consumes three channels. The
                        # identical linear BGRA sampling keeps channel layout matched.
                        inverse = request.output_to_source
                        pixels = cv2.warpPerspective(frame.warp_pixels, inverse, SIZE,
                                                     flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
                        w = inverse[2, 0] * xx + inverse[2, 1] * yy + inverse[2, 2]
                        with np.errstate(divide="ignore", invalid="ignore"):
                            sx = (inverse[0, 0] * xx + inverse[0, 1] * yy + inverse[0, 2]) / w
                            sy = (inverse[1, 0] * xx + inverse[1, 1] * yy + inverse[1, 2]) / w
                        geometry = (sx >= -1e-9) & (sx <= WIDTH-1+1e-9) & (sy >= -1e-9) & (sy <= HEIGHT-1+1e-9)
                        mask = geometry.astype(np.uint8)*255
                        if not safe_support(inverse):
                            mask = cv2.bitwise_and(mask, day3c_headless.rectification_support(rectifier, request))
                        count = cv2.countNonZero(mask)
                        pixels[mask == 0] = 0
                    row.update(warp_ns=now()-begin, valid_pixels=count, output_index=metrics["submitted_frames"])
                    if pixels_out:
                        pixels_out.write(pixels)
                        mask_out.write(mask)
                    start = now()
                    np.copyto(canvas, pixels)
                    composed = now()
                    i420 = converter.convert(canvas)
                    converted = now()
                    child.stdin.write(i420)
                    child.stdin.flush()
                    submitted = now()
                    row.update(compose_ns=composed-start, i420_ns=converted-composed, pipe_ns=submitted-converted,
                               submitted_ns=submitted)
                    metrics["submitted_frames"] += 1
                    ledger.writerow(row)
                child.stdin.close()
                if child.wait(timeout=15):
                    raise RuntimeError("Baseline encoder failed. See encoder.log.")
        except Exception as error:
            with queue.changed:
                queue.error = error
                queue.changed.notify_all()

    def sink(decision):
        frame = decision.frame
        arrival, rect_ns, associated, assoc_ns = detail.pop(frame.frame_id)
        latest = decision.lookahead_observed_ns
        row = dict(frame_id=frame.frame_id, sensor_ns=frame.sensor_ns, observed_ns=frame.observed_ns,
                   status=decision.status, reason=decision.reason, phase=phase,
                   lookahead_sensor_ns=decision.lookahead_sensor_ns or 0, lookahead_observed_ns=latest or 0,
                   arrival_ns=arrival, latest_arrival_ns=observed_to_arrival.get(latest, 0),
                   associated_ns=associated, ready_ns=now(), rectify_ns=rect_ns, input_queue_ns=0,
                   pose_ns=assoc_ns)
        if decision.pose:
            row["pose_ns"] += row["ready_ns"] - smoothing_started
            values = [*decision.pose.measured, *decision.pose.smoothed, *decision.request.source_to_output.ravel()]
            row.update(zip(HEADER[26:], values))
        queue.put((decision, row))

    stream = baseline.make_stream(rectifier.calibration, sink)
    pose_at = stream._pose_at
    drain = stream._drain_window
    smooth = OrientationSmoother._emit
    smoothing_started = 0

    def measured_pose_at(sensor_ns, eof):
        begin = now()
        result = pose_at(sensor_ns, eof)
        after = now()
        if result[0] is not None or result[2]:
            frame = stream.waiting[0]
            arrival, rect_ns, _, _ = detail[frame.frame_id]
            detail[frame.frame_id] = (arrival, rect_ns, after, after-begin)
        return result

    def measured_drain():
        nonlocal phase
        previous = phase
        phase = "tail" if stream.closed else "segment"
        drain()
        phase = previous

    def measured_smooth(smoother):
        nonlocal smoothing_started
        smoothing_started = now()
        return smooth(smoother)

    stream._pose_at = measured_pose_at
    stream._drain_window = measured_drain
    frames = rows(args.capture / "frames.csv")
    samples = [row for row in rows(args.capture / "imu.csv") if row["status"] != "drop_newest"]
    yy, xx = np.ogrid[:HEIGHT, :WIDTH]
    thread = threading.Thread(target=render)
    thread.start()
    instrument = patch.object(OrientationSmoother, "_emit", measured_smooth)
    instrument.start()
    try:
        with queue.changed:
            queue.changed.wait_for(lambda: queue.ready or queue.error)
            if queue.error:
                raise queue.error
        with (args.output / "decoder.log").open("wb") as log, subprocess.Popen(
                decoder_command(args.capture / "raw.mp4"), stdout=subprocess.PIPE, stderr=log) as decoder:
            start = now()
            origin = int(frames[0]["observed_ns"])
            current = 0
            dropped = 0

            def pace(source_ns):
                if args.pace == "realtime" and (delay := start + source_ns - origin - now()) > 0:
                    sleep(delay / 1e9)

            def ingest(limit):
                nonlocal current
                while current < len(samples) and int(samples[current]["read_complete_ns"]) <= limit:
                    row = samples[current]
                    pace(int(row["read_complete_ns"]))
                    begin = now()
                    stream.push_imu(int(row["sample_id"]), int(row["ready_ns"]),
                                    [float(row[k]) for k in ("gx_rad_s", "gy_rad_s", "gz_rad_s")],
                                    valid=row["status"] == "queued" and
                                    all(-32768 < int(row.get(k, 0)) < 32767 for k in ("gx_raw", "gy_raw", "gz_raw")))
                    metrics["imu_dispatch_ns"] += now()-begin
                    current += 1

            for row in frames:
                observed, sensor, frame_id = (int(row[k]) for k in ("observed_ns", "sensor_ns", "frame_id"))
                ingest(observed)
                if row["status"] != "queued":
                    dropped += 1
                    pace(observed)
                    queue.put((None, dict(frame_id=frame_id, sensor_ns=sensor, observed_ns=observed,
                                          status="dropped", reason="camera_ingress_full", phase="stream",
                                          arrival_ns=now(), ready_ns=now())))
                    continue
                begin = now()
                payload = decoder.stdout.read(FRAME_BYTES)
                metrics["decode_wall_ns"] += now()-begin
                if len(payload) != FRAME_BYTES:
                    raise RuntimeError("Video ended before the next queued ledger row")
                pace(observed)
                arrival = now()
                pixels = np.frombuffer(payload, dtype=np.uint8).reshape((HEIGHT, WIDTH, 4))
                rectified = upload.apply(pixels)
                rect_ns = now()-arrival
                detail[frame_id] = (arrival, rect_ns, 0, 0)
                observed_to_arrival[observed] = arrival
                stream.push_frame(RollFrame(frame_id, sensor, observed, pixels, rectified, rect_ns))
            if decoder.stdout.read(1) or decoder.wait():
                raise RuntimeError("Extra frames or failed baseline decode")
            ingest(int(frames[-1]["observed_ns"])+250_000_000)
            stream.finish()
    finally:
        instrument.stop()
        with queue.changed:
            queue.finished = True
            queue.changed.notify_all()
        thread.join()
    if queue.error:
        raise queue.error
    self_usage, child_usage = (resource.getrusage(kind) for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN))
    summary = stream.summary()
    metrics.update(elapsed_ns=now()-start, camera_frames=len(frames), camera_queue_drops=dropped,
                   imu_gaps_at_or_above_10ms=summary["imu_intervals_at_or_above_10ms"],
                   imu_samples=summary["imu_received"], imu_invalid=summary["imu_invalid_observations"],
                   imu_missing_ids=summary["imu_missing_source_ids"], pose_queue_peak=summary["peak_retained_frames"],
                   render_queue_peak=queue.peak, cpu_self_ms=(self_usage.ru_utime+self_usage.ru_stime)*1000,
                   cpu_children_ms=(child_usage.ru_utime+child_usage.ru_stime)*1000, peak_self_rss_kib=self_usage.ru_maxrss,
                   peak_child_rss_kib=child_usage.ru_maxrss)
    write_json(args.output / "metrics.json", metrics)


def percentiles(values):
    if not values:
        return {"n": 0}
    return dict(zip(("n", "median", "p95", "p99"),
                    [len(values), *(round(float(v), 5) for v in np.percentile(values, [50, 95, 99]))]))


def synthetic_contract(directory):
    frames = rows(directory / "frames.csv")
    assert len(frames) == 180
    assert {int(r["frame_id"]): r["reason"] for r in frames if r["status"] != "stabilized"} == {
        0: "before_imu_support", 123: "imu_discontinuity",
        130: "imu_discontinuity", 179: "no_future_imu_support",
    }
    assert all(r["status"] == "stabilized" and r["phase"] == "tail" for r in frames[164:179])
    for row in frames[1:27]:
        assert abs(float(row["qw"])-1) < 1e-12
        assert max(abs(float(row[k])) for k in ("qx", "qy", "qz")) < 1e-12
    metrics = json.loads((directory / "metrics.json").read_text())
    assert metrics["imu_gaps_at_or_above_10ms"] == 1 and metrics["imu_invalid"] == 2
    print("Synthetic identity, exact gap/drop decisions and final tail agree with fixture expectations")


def timing(directory):
    frames = sorted((r for r in rows(directory / "frames.csv") if r["status"] == "stabilized"),
                    key=lambda row: int(row["output_index"]))
    frames = [r for r in frames if r["phase"] == "stream" and
              int(r["lookahead_sensor_ns"])-int(r["sensor_ns"]) >= 470_000_000]
    def ns(row, key):
        return int(row.get(key) or 0)

    measurements = {
        "source_span": lambda r: ns(r, "lookahead_sensor_ns")-ns(r, "sensor_ns"),
        "lookahead_hold": lambda r: ns(r, "latest_arrival_ns")-ns(r, "arrival_ns"),
        "outside_lookahead": lambda r: ns(r, "submitted_ns")-ns(r, "latest_arrival_ns"),
        "arrival_to_pipe": lambda r: ns(r, "submitted_ns")-ns(r, "arrival_ns"),
        "camera_sensor_to_pipe": lambda r: ns(r, "submitted_ns")-ns(r, "sensor_ns"),
        "input_queue": lambda r: ns(r, "input_queue_ns"),
        "render_queue": lambda r: ns(r, "render_start_ns")-ns(r, "ready_ns"),
    }
    for stage in ("pose", "rectify", "warp", "upload", "draw", "readback", "compose", "i420", "pipe"):
        measurements[stage] = lambda r, stage=stage: ns(r, stage+"_ns")
    result = {key: percentiles([measure(r)/1e6 for r in frames]) for key, measure in measurements.items()}
    gaps = [(ns(b, "submitted_ns")-ns(a, "submitted_ns"))/1e6
            for a, b in zip(frames, frames[1:]) if int(b["output_index"]) == int(a["output_index"])+1]
    result["pipe_cadence"] = percentiles(gaps)
    result["sample_fps"] = round(1000/np.mean(gaps), 3) if gaps else None
    # No sensor-to-pipe statistic for replay, because timestamps come from the saved clip.
    if not (directory / "camera.csv").exists():
        result.pop("camera_sensor_to_pipe")
    result["run"] = json.loads((directory / "metrics.json").read_text())
    result["cpu_total_percent"] = round((result["run"]["cpu_self_ms"] + result["run"]["cpu_children_ms"]) *
                                        1e8 / result["run"]["elapsed_ns"], 2)
    return result


def replay_datagrams(bundle, port):
    """Send the sealed TS with its recorded packet boundaries and relative arrival clock."""
    ledger = rows(bundle / "received-datagrams.csv")
    origin = int(ledger[0]["receive_ns"])
    with (bundle / "received.ts").open("rb") as capture, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        start = now()
        for i, row in enumerate(ledger):
            assert int(row["datagram_index"]) == i and int(row["byte_offset"]) == capture.tell()
            count = int(row["bytes"])
            payload = capture.read(count)
            assert len(payload) == count
            wait = start + int(row["receive_ns"]) - origin - now()
            if wait > 0:
                sleep(wait / 1e9)
            assert udp.sendto(payload, ("127.0.0.1", port)) == count
        assert not capture.read(1)
    print(f"Replayed {len(ledger)} original UDP datagrams")


def verify_decode(path, expected, panels=1, marked=False, ids=()):
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                                     "-show_entries", "stream=codec_name,width,height,avg_frame_rate,nb_read_frames",
                                     "-of", "json", str(path)], text=True)
    stream = json.loads(probe)["streams"][0]
    assert (stream["codec_name"], stream["width"], stream["height"], stream["avg_frame_rate"],
            int(stream["nb_read_frames"])) == ("h264", WIDTH*panels, HEIGHT, "30/1", expected), stream
    if not marked:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0",
                        "-f", "null", "-"], check=True)
        return stream
    with subprocess.Popen(decoder_command(path), stdout=subprocess.PIPE) as child:
        count = 0
        for identity in ids:
            payload = child.stdout.read(FRAME_BYTES*panels)
            pixels = np.frombuffer(payload, dtype=np.uint8).reshape(HEIGHT, WIDTH*panels, 4)
            assert baseline.visible_ids(pixels) == [identity % 4096]*panels, (count, identity)
            count += 1
        assert count == expected and not child.stdout.read(1) and not child.wait()
    return stream


def compare(left, right, pixels):
    a = sorted(rows(left / "frames.csv"), key=lambda row: int(row["frame_id"]))
    b = sorted(rows(right / "frames.csv"), key=lambda row: int(row["frame_id"]))
    assert len(a) == len(b)
    keys = ("frame_id", "sensor_ns", "observed_ns", "status", "reason", "output_index",
            "lookahead_sensor_ns", "lookahead_observed_ns")
    kept = 0
    q_error = h_error = max_pixel = mask_xor = color_error = different = 0
    with ExitStack() as stack:
        if pixels:
            ai, am, bi, bm = [stack.enter_context((path / name).open("rb"))
                              for path in (left, right) for name in ("preencode.bgra", "valid.mask")]
        for one, two in zip(a, b):
            assert [one[k] for k in keys] == [two[k] for k in keys], (one, two)
            if one["status"] != "stabilized":
                continue
            for names in (("qw", "qx", "qy", "qz"), ("sw", "sx", "sy", "sz")):
                x, y = (np.array([float(item[k]) for k in names]) for item in (one, two))
                q_error = max(q_error, min(np.linalg.norm(x-y), np.linalg.norm(x+y)))
            h_error = max(h_error, *(abs(float(one[k])-float(two[k])) for k in HEADER[-9:]))
            if pixels:
                mask_a, mask_b = [np.frombuffer(f.read(MASK_BYTES), dtype=np.uint8) for f in (am, bm)]
                mask_xor += np.count_nonzero(mask_a != mask_b)
                valid = (mask_a == 255) & (mask_b == 255)
                assert len(valid) == MASK_BYTES
                images = [np.frombuffer(f.read(FRAME_BYTES), dtype=np.uint8).reshape(-1, 4) for f in (ai, bi)]
                delta = cv2.absdiff(*images)[:, :3]
                delta[~valid] = 0
                max_pixel = max(max_pixel, int(delta.max()))
                color_error += int(delta.sum())
                different += int(np.count_nonzero(delta))
            kept += 1
        if pixels:
            assert not any(f.read(1) for f in (ai, am, bi, bm)), "Extra pre-encode planes"
    ratio = mask_xor / (kept*MASK_BYTES)
    mae = color_error / (kept*MASK_BYTES*3)
    # Quaternion distance is sign-aligned. Interpolation near a fixed-point boundary
    # can move by one OpenCV 1/32-pixel bin even when the transform error is tiny.
    assert q_error <= 1e-11 and h_error <= 1e-8 and ratio <= 1e-6 and mae <= 0.001 and max_pixel <= 16
    result = dict(total=len(a), kept=kept, invalid_or_dropped=len(a)-kept,
                  quaternion_l2_max=q_error, homography_abs_max=h_error, preencode_compared=pixels)
    if pixels:
        result.update(mask_xor_pixels=int(mask_xor), mask_xor_fraction=ratio,
                      different_bgr_components=different, max_bgr_error=max_pixel, bgr_mae_over_raster=mae)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    synth = subs.add_parser("fixture")
    synth.add_argument("--output", type=Path, required=True)
    synth.add_argument("--profile", type=Path, required=True)
    replay = subs.add_parser("python")
    for arg in ("profile", "capture", "c01", "output"):
        replay.add_argument("--" + arg, type=Path, required=True)
    replay.add_argument("--pace", choices=("unpaced", "realtime"), default="unpaced")
    replay.add_argument("--backend", choices=("cpu", "gles", "v3d"), default="cpu")
    replay.add_argument("--library", type=Path)
    replay.add_argument("--encoder", choices=("software", "hardware"), default="software")
    replay.add_argument("--i420", choices=("opencv", "libyuv"), default="opencv")
    replay.add_argument("--dump", action="store_true")
    parity = subs.add_parser("compare")
    parity.add_argument("python", type=Path)
    parity.add_argument("cpp", type=Path)
    parity.add_argument("--pixels", action="store_true")
    contract = subs.add_parser("synthetic-contract")
    contract.add_argument("directory", type=Path)
    bench = subs.add_parser("timing")
    bench.add_argument("directory", type=Path, nargs="+")
    decode = subs.add_parser("decode")
    decode.add_argument("video", type=Path)
    decode.add_argument("--ledger", type=Path)
    decode.add_argument("--expected", type=int)
    decode.add_argument("--panels", type=int, default=1)
    decode.add_argument("--marked", action="store_true")
    udp = subs.add_parser("udp-replay")
    udp.add_argument("bundle", type=Path)
    udp.add_argument("--port", type=int, required=True)
    check = subs.add_parser("provenance")
    check.add_argument("--profile", type=Path, required=True)
    check.add_argument("--launcher", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "fixture":
        fixture(args.output, json.loads(args.profile.read_text()))
    elif args.action == "python":
        python_replay(args)
    elif args.action == "compare":
        print(json.dumps(compare(args.python, args.cpp, args.pixels), indent=2))
    elif args.action == "synthetic-contract":
        synthetic_contract(args.directory)
    elif args.action == "timing":
        print(json.dumps({str(path): timing(path) for path in args.directory}, indent=2))
    elif args.action == "udp-replay":
        replay_datagrams(args.bundle, args.port)
    elif args.action == "decode":
        ids = []
        if args.ledger:
            retained = [r for r in rows(args.ledger) if r.get("output_index", "")]
            retained.sort(key=lambda r: int(r["output_index"]))
            assert [int(r["output_index"]) for r in retained] == list(range(len(retained)))
            ids = [int(r["frame_id"]) for r in retained]
        print(json.dumps(verify_decode(args.video, args.expected if args.expected is not None else len(ids),
                                       args.panels, args.marked, ids), indent=2))
    else:
        profile = json.loads(args.profile.read_text())
        keys = {"R_CI": "R_CI", "OFFSET_NS": "offset_ns", "ZOOM": "zoom",
                "A_MANIFEST_SHA256": "capture_manifest_sha256"}
        wanted = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(args.launcher.read_text()).body
                  if isinstance(n, ast.Assign) and n.targets[0].id in keys}
        assert len(wanted) == len(keys)
        for original, port in keys.items():
            assert wanted[original] == profile[port]
        assert (profile["image_size"], profile["fps"], profile["lookahead"], profile["strength"]) == (
            list(baseline.SIZE), baseline.FPS, baseline.LOOKAHEAD, baseline.STRENGTH)
        print("Release launcher and tracked native profile agree")


if __name__ == "__main__":
    main()
