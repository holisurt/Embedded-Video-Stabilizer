"""Opt-in experimental live XYZ from the approved preview profile, with no C02 promotion."""

import argparse
from contextlib import closing
import csv
from fractions import Fraction
import ipaddress
from pathlib import Path
from time import sleep
from uuid import uuid4

import cv2
import numpy as np

from embedded_video_stabilizer import c03, day3
from embedded_video_stabilizer import live_roll as live
from embedded_video_stabilizer import temporary_rig as roll
from embedded_video_stabilizer.calibration import Calibration, CalibrationProvenance
from embedded_video_stabilizer.capture import CameraFrame, CameraSource, boottime_ns
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.imu import IMU_GAP_NS, GyroBias
from embedded_video_stabilizer.imu.live_capture import logged_imu, observation_writer, startup_bias
from embedded_video_stabilizer.recording import profile_git_state, read_json, rows, write_json, write_rows
from embedded_video_stabilizer.roll_stream import PoseStream, RollFrame
from embedded_video_stabilizer.stab.orientation import rotation_matrix
from embedded_video_stabilizer.stab.warp import rotation_warp
from embedded_video_stabilizer.telemetry import WorkloadClock, intervals, percentiles_ns
from embedded_video_stabilizer.ui import paint_label
from scripts import c02_shutter, day3c_extrinsics as c02, day3c_headless as c05, day3c_lan as lan

LABEL = "EXPERIMENTAL XYZ"
SIZE = (960, 540)
FPS = 30
OPENCV_THREADS = 2
LOOKAHEAD = 15
STRENGTH = 1.0
ZOOM = 1.12
OFFSET_NS = 23_000_000
CAPACITY = 24
GPU_CAPACITY = live.GPU_WORK_CAPACITY + LOOKAHEAD
STEADY_FPS = 29.7
ID_CELLS = 14  # two guard cells and 12 source ID bits
ID_LEFT = SIZE[0] - ID_CELLS * 8 - 6
CUES = {0: "CAMERA_STARTED", 2 * FPS: "ROLL", 5 * FPS: "PITCH", 8 * FPS: "YAW", 11 * FPS: "MOTION_SEQUENCE_COMPLETE"}


def read_profile(path: Path, c01: Path) -> tuple[dict, dict]:
    intrinsics = c02.accepted_intrinsics(c01)
    profile = read_json(path)
    demo = profile["demo"]
    if (
        profile["artifact_type"] != "experimental_xyz_demo_profile" or profile["schema_version"] != 1
        or profile["c02_validation"] != "FAIL" or profile["c01_manifest_sha256"] != c02.C01_MANIFEST
        or profile["camera_signature"] != intrinsics["camera_signature"]
        or profile["offset_convention"] != "t_camera = t_imu + offset"
        or type(profile["offset_ns"]) is not int or profile["offset_ns"] != OFFSET_NS
        or (demo["image_size_px"], demo["fps"], demo["lookahead_frames"], demo["strength"], demo["crop_zoom"])
        != (list(SIZE), FPS, LOOKAHEAD, STRENGTH, ZOOM)
    ):
        raise ValueError("Expected the C01-bound EXPERIMENTAL XYZ profile for the approved preview")
    rotation_matrix(profile["R_CI"])
    for key in ("capture_manifest_sha256", "approved_preview_sha256"):
        value = profile[key]
        if not isinstance(value, str) or len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
            raise ValueError(f"Invalid {key} in experimental profile")
    return profile, intrinsics


def make_stream(rectified: Calibration, sink) -> PoseStream:
    def camera_rate(rate):
        return rectified.R_ci @ (rate - rectified.bias.omega_rad_s)

    def request(measured, smoothed):
        return rotation_warp(rectified, measured, smoothed, zoom=ZOOM)

    return PoseStream(rectified.imu_to_camera_offset_ns, sink, request=request, camera_rate=camera_rate,
                      lookahead=LOOKAHEAD, strength=STRENGTH, frame_capacity=CAPACITY)


class RectifiedV3D(NativeWarp):
    def __init__(self, library: Path, rectifier: c03.Rectifier):
        super().__init__(library, SIZE, require_v3d=True)
        self.rectifier = rectifier
        self.full_support = rectifier.support is None or bool(np.all(rectifier.support == 1))
        self.corners = np.array([[0., 0., 1.], [SIZE[0]-1., 0., 1.],
                                 [0., SIZE[1]-1., 1.], [SIZE[0]-1., SIZE[1]-1., 1.]])
        self.safe_border = 0
        if not self.full_support:
            y, x = np.nonzero(rectifier.support == 0)
            self.safe_border = int(np.minimum.reduce([x, y, SIZE[0]-1-x, SIZE[1]-1-y]).max()) + 2
        self.masked = None
        self.shortcut_count = 0

    def safe_support(self, request) -> bool:
        if self.full_support:
            return True
        points = self.corners @ request.output_to_source.T
        if not (np.all(points[:, 2] > 1e-9) or np.all(points[:, 2] < -1e-9)):
            return False
        coordinates = points[:, :2] / points[:, 2:]
        return bool(np.all(coordinates >= self.safe_border)
                    and np.all(coordinates <= np.asarray(SIZE)-1-self.safe_border))

    def process(self, pixels, request, *, frame_id):
        result, timing = super().process(pixels, request, frame_id=frame_id)
        # A projective mapping with no pole on the raster stays in the convex
        # hull of its four mapped corners. The interior is fully supported.
        if self.safe_support(request):
            self.shortcut_count += 1
            return result, timing
        mask = cv2.bitwise_and(cv2.extractChannel(result, 3), c05.rectification_support(self.rectifier, request))
        if self.masked is None:
            self.masked = np.empty_like(result)
        self.masked.fill(0)
        cv2.copyTo(result, mask, self.masked)
        return self.masked, timing


def stamp_panel(panel, label: str, frame_id: int) -> None:
    paint_label(panel, f"{LABEL} — {label} #{frame_id:04}")
    bits = [1, *((frame_id >> i) & 1 for i in range(12)), 0]
    for i, bit in enumerate(bits):
        x = ID_LEFT + 8*i
        panel[6:22, x:x+8, :3] = 235 if bit else 16


def visible_ids(frame) -> list[int]:
    ids = []
    for left in range(0, frame.shape[1], SIZE[0]):
        samples = frame[14, left + ID_LEFT + 4 : left + ID_LEFT + 8*ID_CELLS : 8, :3]
        bits = (samples.mean(axis=1) > 125).astype(int)
        if len(bits) != ID_CELLS or bits[0] != 1 or bits[-1] != 0:
            raise ValueError("Decoded frame lost its panel ID guards")
        ids.append(sum(int(bit) << i for i, bit in enumerate(bits[1:-1])))
    return ids


class LivePanels:
    def __init__(self, encoder: lan.LanEncoder, *, paired: bool) -> None:
        self.encoder = encoder
        self.paired = paired
        self.buffer = np.empty((SIZE[1], encoder.size[0], 4), dtype=np.uint8)
        self.records: list[tuple] = []

    def __call__(self, processed: live.ProcessedRollFrame) -> None:
        source = processed.source
        begin = boottime_ns()
        if self.paired:
            raw = self.buffer[:, :SIZE[0]]
            np.copyto(raw, source.pixels)
            stamp_panel(raw, "RAW", source.frame_id)
        stabilized = self.buffer[:, -SIZE[0]:]
        np.copyto(stabilized, processed.pixels)
        stamp_panel(stabilized, "STABILIZED", source.frame_id)
        composed = boottime_ns()
        output_index = self.encoder.submitted
        conversion_ns, pipe_ns = self.encoder.submit(self.buffer)
        end = boottime_ns()
        self.records.append((output_index, source.frame_id, source.frame_id if self.paired else "",
                             source.frame_id, source.sensor_ns, source.observed_ns, processed.completion_boottime_ns,
                             end, composed - begin, conversion_ns, pipe_ns, source.preparation_ns))


def experimental_calibration(profile, intrinsics, bias) -> Calibration:
    return Calibration(SIZE, np.asarray(intrinsics["K"], dtype=float), tuple(intrinsics["D"]), "opencv",
                       rotation_matrix(profile["R_CI"]), GyroBias(tuple(bias["gyro_bias_rad_s"]), bias["provenance"]),
                       profile["offset_ns"], "experimental",
                       CalibrationProvenance(uuid4().hex, profile["capture_manifest_sha256"], bias["provenance"]),
                       None)


def send(args, target: Path) -> dict:
    profile, intrinsics = read_profile(args.profile, args.c01)
    model = day3.require_pi()
    cv2.setNumThreads(OPENCV_THREADS)
    count = round(args.seconds * FPS)
    paired = args.layout == "paired"
    size = (SIZE[0] * (2 if paired else 1), SIZE[1])
    config = {
        "label": LABEL, "source": "live camera and live native IMU", "C02": "FAIL",
        "profile_sha256": day3.digest(args.profile), "profile": profile, "model": model,
        "layout": args.layout, "panel_size": SIZE, "output_size": size, "fps": FPS, "expected_frames": count,
        "opencv_threads": cv2.getNumThreads(),
        "lookahead_ms_nominal": LOOKAHEAD*1000/FPS, "requested_exposure_us": c02_shutter.FIXED_EXPOSURE_US,
        "network": {"source_ip": args.source_ip, "destination_ip": args.destination_ip, "port": args.port},
        "git": profile_git_state(), "gpu_library_sha256": day3.digest(args.library),
        "imu_library_sha256": day3.digest(args.imu_lib),
    }
    write_json(target / "sender-config.json", config)
    encoder = lan.LanEncoder(target / "sent.ts", size, args.source_ip, args.destination_ip, args.port)
    monitor = live.ThermalMonitor(target / "health.csv")
    panels = LivePanels(encoder, paired=paired)
    clock = WorkloadClock()
    camera = imu = dispatch = stream = v3d = None
    failure = None
    try:
        with monitor, encoder, (target / "camera.csv").open("x", newline="") as cf, \
                (target / "decisions.csv").open("x", newline="") as df:
            camera_writer = csv.writer(cf)
            camera_writer.writerow(("frame_id", "sequence", "sensor_ns", "observed_ns", "exposure_us", "status"))
            decision_writer = csv.writer(df)
            decision_writer.writerow(("frame_id", "status", "reason", "phase", *live.DECISION_EXTRA))
            print(f"CUE STATIONARY_BIAS_IN_{args.start_delay:g}_SECONDS", flush=True)
            sleep(args.start_delay)
            print("CUE BIAS_STATIONARY", flush=True)
            with logged_imu(target, roll.roll_config()["imu"], timing=False, batch=True,
                            native_library=args.imu_lib) as imu:
                bias = startup_bias(imu, monitor.stop, LABEL)
                monitor.check()
                if bias is None or imu.dropped or imu.native_overflow:
                    raise RuntimeError("Stationary startup bias interrupted or IMU lost observations")
                write_json(target / "bias.json", bias)
                rectifier = c03.Rectifier(experimental_calibration(profile, intrinsics, bias))
                upload = c05.UploadRectifier(rectifier)
                v3d = RectifiedV3D(args.library, rectifier)
                # An IMU segment boundary can release a clipped lookahead window at once.
                dispatch = live.GpuDispatch(lambda: v3d, decision_writer, panels, monitor.stop,
                                            capacity=GPU_CAPACITY)
                stream = make_stream(rectifier.calibration, dispatch)

                def prepare_frame(frame: CameraFrame) -> RollFrame:
                    start = boottime_ns()
                    pixels = upload.apply(frame.pixels)
                    return RollFrame(frame.frame_id, frame.sensor_timestamp_ns, frame.host_observation_ns,
                                     frame.pixels, pixels, boottime_ns()-start)

                def check():
                    monitor.check()
                    dispatch.check()

                def observe(frame: CameraFrame, status: str):
                    camera_writer.writerow((frame.frame_id, frame.camera_sequence, frame.sensor_timestamp_ns,
                                            frame.host_observation_ns, frame.exposure_us, status))
                    if not c02_shutter.fixed_exposure_in_range(frame.exposure_us, frame.exposure_us):
                        raise ValueError(f"Camera exposure outside the C02 fixed-shutter range: {frame.exposure_us} us")
                    cue = CUES.get(frame.frame_id)
                    if cue:
                        print(f"CUE {cue}", flush=True)

                with dispatch:
                    # Start the camera promptly after the bias. Consume native observations before the first frame.
                    live.ingest_imu(stream, imu)
                    with CameraSource(SIZE, fps=FPS, capacity=CAPACITY, rotate_180=False, observe=observe,
                                      limit_frames=count, verify_transform=True,
                                      fixed_exposure_us=c02_shutter.FIXED_EXPOSURE_US) as camera:
                        write_json(target / "camera-configuration.json", camera.configuration)
                        live.drive_camera(camera, imu, stream, profile["camera_signature"], check, decision_writer,
                                          prepare_frame=prepare_frame)
                        dispatch.tail = True
                        stream.finish()
                check()
        monitor.check()
    except (OSError, RuntimeError, ValueError, KeyError, ImportError, cv2.error, KeyboardInterrupt) as error:
        failure = day3.error_description(error) or type(error).__name__

    write_rows(target / "sender-frames.csv",
               ("output_index", "frame_id", "raw_id", "stabilized_id", "sensor_ns", "callback_ns", "gpu_done_ns",
                "submitted_ns", "compose_ns", "i420_conversion_ns", "encoder_pipe_ns", "rectify_ns"), panels.records)
    captured = list(rows(target / "camera.csv")) if (target / "camera.csv").is_file() else []
    decisions = list(rows(target / "decisions.csv")) if (target / "decisions.csv").is_file() else []
    sensor_ns = [int(row["sensor_ns"]) for row in captured]
    sequence = [int(row["sequence"]) for row in captured if row["sequence"]]
    observations = list(rows(target / "imu.csv")) if (target / "imu.csv").is_file() else []
    active_imu = [int(row["ready_ns"]) for row in observations if sensor_ns
                  and sensor_ns[0] - OFFSET_NS - IMU_GAP_NS <= int(row["ready_ns"]) <= sensor_ns[-1] - OFFSET_NS + IMU_GAP_NS]
    progress = encoder.completion_summary() if encoder.progress.is_file() else {}
    log = encoder.log.read_text(errors="replace") if encoder.log.is_file() else ""
    hardware = "Using device /dev/video11" in log and "bcm2835-codec" in log
    tx_steady = intervals([r[7] for r in panels.records[LOOKAHEAD:-LOOKAHEAD]], gap_ns=50_000_000)
    result = {
        "label": LABEL, "C02": "FAIL", "layout": args.layout, "failure": failure,
        "renderer": getattr(dispatch, "renderer", None), "graphics": getattr(dispatch, "graphics_info", None),
        "hardware_encoder": {"codec": "h264_v4l2m2m", "confirmed_bcm2835_video11": hardware, "progress": progress},
        "expected_frames": count, "captured": len(captured), "submitted": encoder.submitted,
        "camera_cadence": intervals(sensor_ns, gap_ns=50_000_000), "camera_sequence_missing":
            sum(max(0, b-a-1) for a, b in zip(sequence, sequence[1:])),
        "camera_queue": {"capacity": CAPACITY, "peak": camera.peak if camera else 0,
                         "drops": sum(row["status"] != "queued" for row in captured)},
        "imu_active_timing": intervals(active_imu, gap_ns=IMU_GAP_NS-1),
        "imu_queue": {"drops": imu.dropped if imu else None, "peak": imu.peak if imu else None,
                      "capacity": imu.pending.maxsize if imu else None,
                      "native_fifo_peak": imu.native_peak if imu else None,
                      "native_fifo_overflow": imu.native_overflow if imu else None},
        "pose": stream.summary() if stream else None,
        "gpu_queue": {"capacity": dispatch.queue.maxsize, "peak": dispatch.peak,
                      "overflow": dispatch.overflow is not None,
                      "max_wait_ms": dispatch.max_queue_wait_ns / 1e6} if dispatch else None,
        "decision_outcomes": {s: sum(d["status"] == s for d in decisions) for s in ("stabilized", "invalid", "dropped")},
        "steady_encoder_pipe_cadence": tx_steady, "lookahead_frames": LOOKAHEAD,
        "lookahead_ms_nominal": LOOKAHEAD*1000/FPS,
        "measured_sensor_time_lookahead": percentiles_ns(int(d["lookahead_sensor_span_ns"]) for d in decisions
            if d.get("lookahead_sensor_span_ns") and d["phase"] == "stream"),
        "latency_boundary": "Pi CLOCK_BOOTTIME at libcamera SensorTimestamp to completed encoder input pipe write",
        "sensor_to_encoder_pipe": percentiles_ns(r[7]-r[4] for r in panels.records[LOOKAHEAD:-LOOKAHEAD]),
        "sensor_to_gpu_done": percentiles_ns(r[6]-r[4] for r in panels.records[LOOKAHEAD:-LOOKAHEAD]),
        "compose": percentiles_ns(r[8] for r in panels.records), "i420": percentiles_ns(r[9] for r in panels.records),
        "encoder_pipe_write": percentiles_ns(r[10] for r in panels.records), "encoder_drain_ms": encoder.drain_ns/1e6,
        "source_rectification": percentiles_ns(r[11] for r in panels.records),
        "verified_full_support_shortcuts": v3d.shortcut_count if v3d else 0,
        "performance": clock.summary(), "health": monitor.summary(),
    }
    result["status"] = "PASS" if (
        failure is None and hardware and len(captured) == encoder.submitted == count
        and progress.get("final_reported_frame_count") == count and result["camera_sequence_missing"] == 0
        and result["camera_queue"]["drops"] == 0 and imu and not imu.dropped and not imu.native_overflow
        and result["imu_active_timing"].get("gaps_over_limit") == 0 and not dispatch.overflow
        and (tx_steady["fps_or_hz"] or 0) >= STEADY_FPS and result["decision_outcomes"]["stabilized"] == count
    ) else "FAIL"
    write_json(target / "metrics.json", result)
    print(f"{result['status']} {LABEL}: {encoder.submitted}/{count} submitted, {result['renderer']}, {failure or ''}", flush=True)
    return result


def audit(sender: Path, receiver: Path, output: Path) -> dict:
    lan.verify_bundle(sender)
    lan.verify_bundle(receiver)
    config = read_json(sender / "sender-config.json")
    sent = sender / "sent.ts"
    got = receiver / "received.ts"
    same_bytes = day3.digest(sent) == day3.digest(got)
    stream, pts = lan.probe_video(got)
    decoded = lan.decoded_hashes(got)
    canvas = cv2.VideoCapture(str(got), cv2.CAP_FFMPEG)
    observed = []
    with closing(_images(canvas)) as images:
        for frame in images:
            observed.append(visible_ids(frame))
    records = list(rows(sender / "sender-frames.csv"))
    expected = [[int(row[key]) for key in ("raw_id", "stabilized_id") if row[key]] for row in records]
    p0 = int(pts[0]["pts"]) if pts else 0
    pts_ids = [lan.mapped_id(int(row["pts"]), p0, Fraction(stream["time_base"])) for row in pts]
    receiver_metrics = read_json(receiver / "metrics.json")
    sender_metrics = read_json(sender / "metrics.json")
    n = config["expected_frames"]
    fps = receiver_metrics["observed_steady_decode_cadence"]["fps_or_hz"]
    match = observed == expected
    complete = len(decoded) == len(pts) == len(observed) == len(records) == receiver_metrics["decoded_observed"] == n
    frame_ids = [p[-1] for p in observed]
    result = {
        "label": LABEL, "C02": "FAIL", "scope": config["source"], "layout": config["layout"],
        "same_sender_receiver_ts_bytes": same_bytes, "stream": stream, "expected": n,
        "saved_decoded": len(decoded), "live_decoded": receiver_metrics["decoded_observed"],
        "detected_frame_ids": frame_ids, "panel_ids_match_sender_ledger": match,
        "missing_source_frame_ids": sorted(set(range(n)).difference(frame_ids)),
        "contiguous_pts": pts_ids == list(range(len(records))), "complete": complete,
        "receiver_fps": fps, "sender_fps": sender_metrics["steady_encoder_pipe_cadence"]["fps_or_hz"],
        "receiver_first_udp_to_first_decode_ms": receiver_metrics["first_datagram_to_first_decode_ms"],
        "receiver_last_udp_to_last_decode_ms": receiver_metrics["last_datagram_to_last_decode_ms"],
        "cross_host_screen_latency_ms": None,
    }
    result["status"] = "PASS" if (sender_metrics["status"] == receiver_metrics["status"] == "PASS"
        and same_bytes and match and complete and result["contiguous_pts"]
        and frame_ids == list(range(n)) and (fps or 0) >= STEADY_FPS) else "FAIL"
    write_json(output, result)
    return result


def _images(canvas):
    try:
        if not canvas.isOpened():
            raise OSError("Could not open receiver TS for marker verification")
        while True:
            ok, image = canvas.read()
            if not ok:
                break
            yield image
    finally:
        canvas.release()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    tx = modes.add_parser("send")
    for name in ("output", "profile", "c01", "library", "imu-lib"):
        tx.add_argument(f"--{name}", required=True, type=Path)
    tx.add_argument("--seconds", type=float, default=14)
    tx.add_argument("--start-delay", type=float, default=5)
    tx.add_argument("--layout", choices=("paired", "stabilized"), default="paired")
    tx.add_argument("--source-ip", default="10.42.0.2", type=lambda x: str(ipaddress.IPv4Address(x)))
    tx.add_argument("--destination-ip", default="10.42.0.1", type=lambda x: str(ipaddress.IPv4Address(x)))
    tx.add_argument("--port", type=int, default=5600)
    rx = modes.add_parser("receive")
    rx.add_argument("--output", required=True, type=Path)
    rx.add_argument("--bind-ip", default="10.42.0.1")
    rx.add_argument("--source-ip", default="10.42.0.2")
    rx.add_argument("--port", type=int, default=5600)
    rx.add_argument("--preview-port", type=int, default=5601)
    rx.add_argument("--startup-timeout", type=float, default=150)
    rx.add_argument("--expected-frames", type=int, default=420)
    verify = modes.add_parser("audit")
    for name in ("sender", "receiver", "output"):
        verify.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "send":
        if not (3 <= args.seconds <= 60 and 0 <= args.start_delay <= 60 and 1 <= args.port <= 65535):
            parser.error("Duration must be 3–60 seconds and startup countdown 0–60 seconds")
        day3.require_pi()
        read_profile(args.profile, args.c01)
        with c05.sealed_evidence(args.output, failure_scope=LABEL) as target:
            send(args, target)
        result = read_json(args.output / "metrics.json")
    elif args.mode == "receive":
        args.label = LABEL
        result = lan.receive(args)
    else:
        if args.output.exists():
            parser.error("Choose a fresh audit output")
        result = audit(args.sender, args.receiver, args.output)
        print(result["status"], "live XYZ reconciliation", flush=True)
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
