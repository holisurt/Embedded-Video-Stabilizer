"""Stream and audit C05 synthetic XYZ replay over the Phase 3B LAN transport."""

import argparse
from collections import Counter
from fractions import Fraction
import ipaddress
from itertools import zip_longest
import json
from pathlib import Path
import platform
import re
import socket
import subprocess
from threading import Thread
from time import perf_counter_ns

import cv2
import numpy as np

from embedded_video_stabilizer import c03, day3
from embedded_video_stabilizer.encode import HardwareEncoder
from embedded_video_stabilizer.encode.mpegts import PACKET_SIZE
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import (
    profile_git_state, read_json, rows, write_json, write_rows,
)
from embedded_video_stabilizer.replay_prefetch import ReplayDecoder
from embedded_video_stabilizer.telemetry import intervals, percentiles_ns, pi_health
from scripts import day3c_headless as c05

C05_REVISION = "4a24b88dd67da9b44476830af3decb13246cd4a6"
C05_SEAL = "834aed1c8f58bab242ecd4181417aacf2390ab8f30b41e41738efd172feb6e88"
SOCKET_BUFFER = 1_048_576
START_TIMEOUT_S = 30
EOF_IDLE_S = 1.5
PROBE_BYTES = 32_768
ANALYZE_US = 100_000
FRAME_LOG = re.compile(r"Parsed_showinfo_.*\bn:\s*(\d+)\s+pts:\s*(-?\d+)")
FILTER_CLOCK = re.compile(r"Parsed_showinfo_.*config in time_base:\s*(\d+/\d+)")


def environment() -> dict:
    version = subprocess.check_output(["ffmpeg", "-version"], text=True, timeout=5).splitlines()[0]
    return {"git": profile_git_state(), "system": platform.platform(), "ffmpeg": version}


def verify_c05(path: Path) -> dict:
    manifest = path / "SHA256SUMS"
    if day3.digest(manifest) != C05_SEAL or manifest.read_text() != day3.evidence_manifest(path):
        raise ValueError("Supply the original, complete C05 PASS bundle")
    info = read_json(path / "metrics.json")
    if (info["status"] != "PASS" or info["git"]["revision"] != C05_REVISION
            or info["sources"]["c03_manifest_sha256"] != c05.C03_SEAL):
        raise ValueError("C05 PASS provenance differs from the audited XYZ baseline")
    return info


class LanEncoder(HardwareEncoder):
    """Encode once and mux a Pi reference tap while the same stream is sent by UDP."""

    def __init__(self, target: Path, size: tuple[int, int], source: str, destination: str, port: int):
        super().__init__(target, size, fps=c05.FPS, bitrate=c05.BITRATE * (size[0] // c05.SIZE[0]))
        self.udp = f"udp://{destination}:{port}?localaddr={source}&pkt_size={PACKET_SIZE}"

    def command(self) -> list[str]:
        # The tee slaves both use the Phase 3B zero-delay MPEG-TS and resend-header profile.
        mux = "[f=mpegts:flush_packets=1:max_delay=0:mpegts_flags=+resend_headers]"
        target = str(self.target)
        if any(char in target for char in "|[]\\'"):
            raise ValueError("LAN output directory contains FFmpeg tee metacharacters")
        return [*self.input_command(), "-g", str(c05.FPS), "-bf", "0", "-map", "0:v:0",
                "-f", "tee", f"{mux}{self.udp}|{mux}{target}"]


class LanRender(c05.RenderAndSubmit):
    """Send the C05 output or a pair from the same rectified source frame."""

    def __init__(self, backend, encoder, rectifier, *, paired: bool):
        super().__init__(backend, encoder, rectifier)
        self.paired = paired
        w, h = c05.SIZE
        if paired:
            # The retained stabilized panel is a view of the exact composite passed to the encoder.
            del self.pixels
            self.panels = np.zeros((c05.COUNT, h, 2 * w, 4), dtype=np.uint8)
            self.panels.fill(0)
            self.pixels = self.panels[:, :, w:, :]
        self.compose_ns: list[int] = []

    def prefetch_pair(self, pixels):
        return self.upload_rectifier.apply(pixels), pixels

    def prepare_upload(self, pixels):
        return pixels if self.paired else super().prepare_upload(pixels)

    def __call__(self, frame, pose, ready_ns, ready_id, smoothing_ns, phase):
        super().__call__(frame, pose, ready_ns, ready_id, smoothing_ns, phase)
        self.records[-1]["prefetch_prepare_pair_ns"] = frame.prepare_ns

    def submit(self, stabilized, source: c05.InputFrame) -> tuple[int, int]:
        started = perf_counter_ns()
        if self.paired:
            w, _ = c05.SIZE
            if source.paired_pixels is None:
                raise ValueError("Missing prepared RAW panel for paired XYZ frame")
            panel = self.panels[source.frame_id]
            np.copyto(panel[:, :w], source.paired_pixels)
            stabilized = panel
        self.compose_ns.append(perf_counter_ns() - started)
        return self.encoder.submit(stabilized)


def send(args) -> dict:
    baseline = verify_c05(args.c05)
    replay, c04 = c05.verify_sources(args.reference, args.parity, args.library)
    model = day3.require_pi()
    c05.day3c_gpu.check_cpu_revision(c05.CPU_REVISION)
    source = args.reference / "fixture/raw.mp4"
    cv2.setNumThreads(4)
    rectifier = c03.Rectifier(replay.calibration)
    orientations = c03.frame_orientations(replay)
    w, h = c05.SIZE
    paired = args.layout == "paired"
    size = (2 * w if paired else w, h)
    health_before = pi_health()
    with c05.sealed_evidence(args.output) as out, NativeWarp(args.library, c05.SIZE, require_v3d=True) as backend:
        if backend.renderer != c04["renderer"]:
            raise RuntimeError("Current renderer differs from the verified C04 V3D renderer")
        encoder = LanEncoder(out / "sent.ts", size, args.source_ip, args.destination_ip, args.port)
        render = LanRender(backend, encoder, rectifier, paired=paired)
        config = environment() | {
            "scope": "synthetic XYZ only; C02 calibration FAIL", "layout": args.layout,
            "pi_model": model, "renderer": backend.renderer, "graphics": backend.graphics_info,
            "c05_revision": C05_REVISION, "c05_manifest_sha256": C05_SEAL,
            "c03_manifest_sha256": c05.C03_SEAL, "c04_manifest_sha256": c05.C04_SEAL,
            "native_library_sha256": c04["native_library_sha256"], "fps": c05.FPS,
            "encoded_size_px": size, "panel_size_px": c05.SIZE, "crop_zoom": c05.ZOOM,
            "lookahead_frames": c05.LOOKAHEAD, "opencv_threads": cv2.getNumThreads(),
            "rectification_boundary": "decode prefetch before admission" if paired else "after pose readiness",
            "raw_panel": "original sealed source pixels, uncropped and unrectified" if paired else None,
            "udp": encoder.udp, "prefetch_capacity": c05.PREFETCH_CAPACITY, "encoder_application_queue": 0,
            "i420_backend": encoder.converter.backend, "bitrate_bps": encoder.bitrate,
            "ffmpeg_command": encoder.command(), "pi_health_before": health_before,
        }
        write_json(out / "sender-config.json", config)
        prefetch = render.prefetch_pair if paired else None
        with (ReplayDecoder(source, c05.SIZE, fps=c05.FPS, capacity=c05.PREFETCH_CAPACITY,
                            prepare=prefetch) as decoder, encoder):
            counts = c05.pace(decoder, orientations.quaternions, render)
        records = render.records
        for row, stamp, compose_ns in zip(records, replay.frame_timestamps_ns, render.compose_ns, strict=True):
            row.update(source_sensor_timestamp_ns=stamp, compose_ns=compose_ns)
        write_rows(out / "sender-frames.csv", records[0], (r.values() for r in records))
        progress = encoder.completion_summary()
        cadence = intervals([r["admission_ns"] for r in records], gap_ns=50_000_000)
        steady = [r for r in records if r["phase"] == "steady"]
        output_cadence = intervals([r["submitted_ns"] for r in steady], gap_ns=50_000_000)
        parity = c05.compare(args.reference, out, render)
        gates = {
            "hardware_encode_and_complete_sender_accounting": counts["inputs"] == counts["outputs"]
            == encoder.submitted == progress["final_reported_frame_count"] == c05.COUNT,
            "preencode_c05_parity": parity["frames"] == c05.COUNT and not parity["failed_frame_ids"],
            "clipped_tail": counts["eof_drained_frames"] == c05.LOOKAHEAD,
            "source_and_steady_pipe_cadence": min(cadence["fps_or_hz"], output_cadence["fps_or_hz"])
            >= c05.MIN_STEADY_FPS,
        }
        write_json(out / "metrics.json", {
            "status": "PASS" if all(gates.values()) else "FAIL", "gates": gates,
            "accounting": counts | {"submitted": encoder.submitted, "prefetch_peak": decoder.peak},
            "source_admission": cadence, "steady_pipe": output_cadence, "parity": parity, "ffmpeg": progress,
            "pi_clock": "perf_counter_ns; FFmpeg progress separately sampled in CLOCK_BOOTTIME",
            "encoder_mux_drain_ms": encoder.drain_ns / 1e6, "pi_health_after": pi_health(),
            "steady_timing": {n: percentiles_ns(r[k] for r in steady) for n, k in
                              (c05.TIMINGS | {"compose": "compose_ns", "prefetch_prepare_pair": "prefetch_prepare_pair_ns"}).items()},
            "c05_baseline_steady_timing": baseline["timing"]["by_phase"]["steady"],
            "c05_baseline_steady_fps": baseline["timing"]["steady_submission"]["fps_or_hz"],
        })
    return read_json(args.output / "metrics.json")


def receiver_command() -> list[str]:
    # Same low-delay probes and single decode thread as the Phase 3B receiver.
    return ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "info", "-xerror",
            "-copyts", "-an", "-f", "mpegts", "-probesize", str(PROBE_BYTES), "-analyzeduration", str(ANALYZE_US),
            "-flags", "low_delay", "-threads", "1", "-i", "pipe:0", "-map", "0:v:0",
            "-vf", "showinfo=checksum=0", "-fps_mode", "passthrough", "-f", "null", "-"]


def observe_decode(stream, log, frames, clocks) -> None:
    for line in stream:
        observed = perf_counter_ns()
        text = line.decode(errors="replace")
        if match := FRAME_LOG.search(text):
            frames.append((int(match[1]), int(match[2]), observed))
        if match := FILTER_CLOCK.search(text):
            clocks.append(match[1])
        log.write(text)


def receive(args) -> dict:
    expected = getattr(args, "expected_frames", c05.COUNT)
    startup_timeout = getattr(args, "startup_timeout", START_TIMEOUT_S)
    preview_port = getattr(args, "preview_port", None)
    scope = getattr(args, "label", "C06 synthetic XYZ")
    with c05.sealed_evidence(args.output, failure_scope=scope) as out, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, SOCKET_BUFFER)
        udp.bind((args.bind_ip, args.port))
        udp.settimeout(startup_timeout)
        config = environment() | {
            "scope": scope, "bind_ip": args.bind_ip, "source_ip": args.source_ip, "port": args.port,
            "requested_socket_buffer_bytes": SOCKET_BUFFER,
            "effective_socket_buffer_bytes": udp.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF),
            "startup_timeout_s": startup_timeout, "eof_idle_s": EOF_IDLE_S,
            "expected_frames": expected, "loopback_preview_port": preview_port,
            "clock": "Laptop perf_counter_ns at recvfrom return and at showinfo stderr line read",
            "receiver_command": receiver_command(),
        }
        write_json(out / "receiver-config.json", config)
        packets, frames, clocks = [], [], []
        foreign_packets = 0
        bytes_received = 0
        preview_send_errors = 0
        finish_reason = "no_source_packets"
        with ((out / "received.ts").open("xb") as captured,
              (out / "receiver-ffmpeg.log").open("x", encoding="utf-8") as log,
              socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as preview,
              subprocess.Popen(receiver_command(), stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                               stdout=subprocess.DEVNULL, bufsize=0) as ffmpeg):
            preview.setblocking(False)
            reader = Thread(target=observe_decode, args=(ffmpeg.stderr, log, frames, clocks), daemon=True)
            reader.start()
            print(f"READY {args.bind_ip}:{args.port}", flush=True)
            write_error = None
            try:
                while True:
                    try:
                        data, peer = udp.recvfrom(65_535)
                    except TimeoutError:
                        break
                    observed = perf_counter_ns()
                    if peer[0] != args.source_ip:
                        foreign_packets += 1
                        continue
                    udp.settimeout(EOF_IDLE_S)
                    finish_reason = "source_idle_after_last_datagram"
                    packets.append((len(packets), observed, bytes_received, len(data)))
                    bytes_received += captured.write(data)
                    if preview_port is not None:
                        try:
                            preview.sendto(data, ("127.0.0.1", preview_port))
                        except OSError:
                            preview_send_errors += 1
                    if write_error is None:
                        pending = memoryview(data)
                        try:
                            while pending:
                                pending = pending[ffmpeg.stdin.write(pending):]
                        except BrokenPipeError as error:
                            write_error = str(error)
            finally:
                ffmpeg.stdin.close()
                try:
                    ffmpeg.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    ffmpeg.kill()
                    ffmpeg.wait()
                reader.join(timeout=3)
        fields = ("receiver_index", "transport_pts", "observed_decode_ns")
        write_rows(out / "receiver-frames.csv", fields, frames)
        write_rows(out / "received-datagrams.csv", ("datagram_index", "receive_ns", "byte_offset", "bytes"), packets)
        write_json(out / "metrics.json", {
            "status": "PASS" if len(frames) == expected and ffmpeg.returncode == 0 and not write_error else "FAIL",
            "scope": scope,
            "decoded_observed": len(frames), "time_base": clocks, "decoder_exitcode": ffmpeg.returncode,
            "decoder_pipe_error": write_error, "received_datagrams": len(packets), "bytes_received": bytes_received,
            "foreign_datagrams": foreign_packets, "finish_reason": finish_reason,
            "loopback_preview_send_errors": preview_send_errors,
            "observed_decode_cadence": intervals([row[2] for row in frames], gap_ns=50_000_000),
            "observed_steady_decode_cadence": intervals([row[2] for row in frames[15:-15]], gap_ns=50_000_000),
            "first_datagram_to_first_decode_ms": (frames[0][2] - packets[0][1]) / 1e6 if frames and packets else None,
            "last_datagram_to_last_decode_ms": (frames[-1][2] - packets[-1][1]) / 1e6 if frames and packets else None,
        })
    return read_json(args.output / "metrics.json")


def probe_video(path: Path) -> tuple[dict, list[dict]]:
    probe = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames", "-show_entries",
        "stream=codec_name,width,height,time_base,avg_frame_rate:frame=pts", "-of", "json", str(path),
    ], text=True, timeout=20)
    info = json.loads(probe)
    stream, = info["streams"]
    return stream, info["frames"]


def decoded_hashes(path: Path) -> list[str]:
    hashes = subprocess.check_output([
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-copyts", "-threads", "1",
        "-i", str(path), "-map", "0:v:0", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough",
        "-f", "framehash", "-hash", "sha256", "pipe:1",
    ], text=True, timeout=30)
    return [line.rsplit(",", 1)[1].strip() for line in hashes.splitlines() if line and not line.startswith("#")]


def mapped_id(pts: int, first: int, time_base: Fraction) -> int | None:
    ordinal = (pts - first) * time_base * c05.FPS
    return int(ordinal) if ordinal.denominator == 1 else None


def reconcile(sender_rows, observed_rows, sent_pts, received_pts, sent_hash, receive_hash,
              sender_tb: Fraction, receiver_tb: Fraction, observed_tb: Fraction) -> tuple[list[dict], dict]:
    """Join expected inputs and decoded output by display order and exact normalized PTS."""
    records = []
    first_sent, first_received = sent_pts[0], received_pts[0]
    received_ids = [mapped_id(pts, first_received, receiver_tb) for pts in received_pts]
    for i, (src, seen, tx, rx, tx_hash, rx_hash) in enumerate(
            zip_longest(sender_rows, observed_rows, sent_pts, received_pts, sent_hash, receive_hash)):
        expected_id = int(src["frame_id"]) if src is not None else None
        sent_id = mapped_id(tx, first_sent, sender_tb) if tx is not None else None
        received_id = mapped_id(rx, first_received, receiver_tb) if rx is not None else None
        observed_pts = int(seen["transport_pts"]) if seen is not None else None
        observed_index = int(seen["receiver_index"]) if seen is not None else None
        source_pts = int(src["input_pts_ns"]) if src is not None else None
        pts_ok = (rx is not None and observed_pts is not None and observed_index == i
                  and observed_pts * observed_tb == rx * receiver_tb)
        lineage = (expected_id is not None and expected_id == sent_id == received_id == i
                   and int(src["output_index"]) == i and source_pts == (i * 1_000_000_000 + 15) // 30
                   and pts_ok)
        records.append({
            "ordinal": i, "source_id": expected_id, "phase": src["phase"] if src is not None else "",
            "source_pts_ns": source_pts, "sender_ts_pts": tx, "sender_ts_frame_id": sent_id,
            "received_ts_pts": rx, "received_ts_frame_id": received_id, "observed_decode_pts": observed_pts,
            "observed_decode_index": observed_index,
            "observed_decode_ns": int(seen["observed_decode_ns"]) if seen is not None else None,
            "sender_decoded_sha256": tx_hash, "receiver_decoded_sha256": rx_hash,
            "content_matches": tx_hash is not None and tx_hash == rx_hash, "lineage_matches": lineage,
        })
    duplicates = sum(n - 1 for value, n in Counter(received_ids).items() if value is not None and n > 1)
    return records, {
        "source_frames": len(sender_rows), "sender_tap_decoded": len(sent_pts),
        "receiver_observed_decode": len(observed_rows), "receiver_recording_decoded": len(received_pts),
        "receiver_missing_pts_slots": len(set(range(c05.COUNT)) - set(received_ids)),
        "receiver_duplicate_pts_slots": duplicates,
        "receiver_out_of_order_pts": sum(b < a for a, b in zip(received_pts, received_pts[1:])),
        "lineage_mismatches": sum(not r["lineage_matches"] for r in records),
        "content_mismatches": sum(not r["content_matches"] for r in records),
        "tail_frames_matched": sum(r["phase"] == "eof_drain" and r["lineage_matches"] and r["content_matches"]
                                   for r in records),
    }


def verify_bundle(path: Path) -> None:
    if (path / "SHA256SUMS").read_text() != day3.evidence_manifest(path):
        raise ValueError(f"Evidence seal mismatch at {path}")


def audit(args) -> dict:
    for path in (args.sender, args.receiver):
        verify_bundle(path)
    with c05.sealed_evidence(args.output) as out:
        sender_info = read_json(args.sender / "metrics.json")
        sender_config = read_json(args.sender / "sender-config.json")
        receiver_info = read_json(args.receiver / "metrics.json")
        receiver_config = read_json(args.receiver / "receiver-config.json")
        sender_file, receiver_file = args.sender / "sent.ts", args.receiver / "received.ts"
        tx_stream, tx = probe_video(sender_file)
        rx_stream, rx = probe_video(receiver_file)
        tx_base, rx_base = Fraction(tx_stream["time_base"]), Fraction(rx_stream["time_base"])
        receiver_clocks = set(receiver_info["time_base"])
        if len(receiver_clocks) != 1:
            raise ValueError(f"Expected one receiver decode time base, got {receiver_clocks}")
        observed_base = Fraction(receiver_clocks.pop())
        compared, accounting = reconcile(list(rows(args.sender / "sender-frames.csv")),
                                         list(rows(args.receiver / "receiver-frames.csv")),
                                         [int(r["pts"]) for r in tx], [int(r["pts"]) for r in rx],
                                         decoded_hashes(sender_file), decoded_hashes(receiver_file),
                                         tx_base, rx_base, observed_base)
        write_rows(out / "frame-accounting.csv", compared[0], (r.values() for r in compared))
        matched_steady = [r["observed_decode_ns"] for r in compared
                          if r["phase"] == "steady" and r["lineage_matches"]]
        all_decode = [r["observed_decode_ns"] for r in compared if r["observed_decode_ns"] is not None]
        steady = intervals(matched_steady, gap_ns=50_000_000)
        expected_size = tuple(sender_config["encoded_size_px"])
        byte_match = day3.digest(sender_file) == day3.digest(receiver_file)
        gates = {
            "live_sender_delivery": sender_info["status"] == "PASS",
            "receiver_delivery": receiver_info["status"] == "PASS",
            "exact_counts_and_sequence": all(accounting[n] == c05.COUNT for n in
                                             ("source_frames", "sender_tap_decoded", "receiver_observed_decode",
                                              "receiver_recording_decoded"))
            and not any(accounting[n] for n in ("receiver_missing_pts_slots", "receiver_duplicate_pts_slots",
                                                "receiver_out_of_order_pts", "lineage_mismatches")),
            "codec_content_order_and_tail": not accounting["content_mismatches"]
            and accounting["tail_frames_matched"] == c05.LOOKAHEAD,
            "matched_transport_bytes": byte_match,
            "reviewed_receiver_cadence": len(matched_steady) == 120
            and steady["fps_or_hz"] >= c05.MIN_STEADY_FPS,
            "headless_540p30": all((m["width"], m["height"]) == expected_size and m["codec_name"] == "h264"
                                   and m["avg_frame_rate"] == "30/1" for m in (tx_stream, rx_stream)),
            "same_c06_revision": sender_config["git"] == receiver_config["git"] == profile_git_state()
            and not receiver_config["git"]["working_tree_dirty"],
        }
        pts_rate = ((len(rx) - 1) / float((int(rx[-1]["pts"]) - int(rx[0]["pts"])) * rx_base)
                    if len(rx) > 1 else None)
        write_json(out / "metrics.json", {
            "status": "PASS" if all(gates.values()) else "FAIL", "scope": "headless synthetic XYZ replay",
            "c02_calibration": "FAIL; measured camera–IMU XYZ blocked", "layout": sender_config["layout"],
            "gates": gates, "accounting": accounting,
            "sender_manifest_sha256": day3.digest(args.sender / "SHA256SUMS"),
            "receiver_manifest_sha256": day3.digest(args.receiver / "SHA256SUMS"),
            "sent_ts_sha256": day3.digest(sender_file), "received_ts_sha256": day3.digest(receiver_file),
            "sender_stream": tx_stream, "receiver_stream": rx_stream,
            "pts_mapping": {"sender_first": int(tx[0]["pts"]), "receiver_first": int(rx[0]["pts"]),
                            "sender_time_base": str(tx_base), "receiver_time_base": str(rx_base),
                            "live_filter_time_base": str(observed_base),
                            "formula": "frame_id = (PTS - first_PTS) * time_base * 30 (exact integer)",
                            "source_id_30fps_pts": "C03 source frame IDs with CFR PTS rounded to ns"},
            "cadence": {"source_admission": sender_info["source_admission"], "sender_steady_pipe": sender_info["steady_pipe"],
                        "receiver_nominal_pts_fps": pts_rate, "receiver_steady_decode": steady,
                        "receiver_all_decode": intervals(all_decode, gap_ns=50_000_000),
                        "steady_boundary_ns": [matched_steady[0], matched_steady[-1]] if matched_steady else []},
            "latency": {"pi_clock": sender_info["pi_clock"], "laptop_clock": receiver_config["clock"],
                        "pi_steady_admission_to_pipe": sender_info["steady_timing"]["admission_to_submit"],
                        "c05_steady_admission_to_pipe": sender_info["c05_baseline_steady_timing"]["admission_to_submit"],
                        "laptop_first_datagram_to_first_decode_ms": receiver_info["first_datagram_to_first_decode_ms"],
                        "laptop_last_datagram_to_last_decode_ms": receiver_info["last_datagram_to_last_decode_ms"],
                        "cross_host": "UNVERIFIED; no measured inter-host clock offset",
                        "display": "SKIPPED; headless decoder observation"},
        })
    return read_json(args.output / "metrics.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="role", required=True)
    sender = sub.add_parser("send")
    receiver = sub.add_parser("receive")
    review = sub.add_parser("audit")
    for command in (sender, receiver, review):
        command.add_argument("--output", type=Path, required=True)
    for command in (sender, receiver):
        command.add_argument("--source-ip", type=ipaddress.IPv4Address, default="10.42.0.2")
        command.add_argument("--port", type=int, choices=range(1, 65536), metavar="PORT", default=5600)
    sender.add_argument("--destination-ip", type=ipaddress.IPv4Address, default="10.42.0.1")
    sender.add_argument("--layout", choices=("stabilized", "paired"), default="stabilized")
    for name in ("reference", "parity", "library", "c05"):
        sender.add_argument(f"--{name}", type=Path, required=True)
    receiver.add_argument("--bind-ip", type=ipaddress.IPv4Address, default="10.42.0.1")
    for name in ("sender", "receiver"):
        review.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    for name in ("source_ip", "destination_ip", "bind_ip"):
        if hasattr(args, name):
            setattr(args, name, str(getattr(args, name)))
    result = {"send": send, "receive": receive, "audit": audit}[args.role](args)
    print(f"C06 {args.role} {result['status']} {args.output}", flush=True)
    if result["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
