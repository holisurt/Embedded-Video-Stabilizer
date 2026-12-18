"""C05 paced headless XYZ replay of the audited C03/C04 synthetic clip on Pi."""

import argparse
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from itertools import zip_longest
import json
from pathlib import Path
import subprocess
from time import perf_counter_ns, sleep
import traceback

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer import c03, day3
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import (
    ReplayDataset, decode_video, frame_pts_ns, load_replay, profile_git_state, read_json, rows,
    staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.replay_prefetch import DecodedReplayFrame, ReplayDecoder
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother, SmoothedOrientation
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, rotation_warp, warp_cpu
from embedded_video_stabilizer.telemetry import intervals, percentiles_ns, pi_health
from scripts import day3c_gpu

CPU_REVISION = "6ccf5d9c9d42e10fdb22b8eda439063f9b3606a9"
GPU_REVISION = "c275452d7e0882d3ba266bc1a8866864f6e57a60"
C03_SEAL = "1659ef6fcf1f367be291d43d02ce50bd85898e715d7ea2eea47caec916e5d8d2"
C04_SEAL = "888e1f34ebe5566ab28c9a056f1691e4e1f397c4295603ec32b0be32346f72ee"
SIZE = (960, 540)
FPS = 30
COUNT = 150
LOOKAHEAD = 15
PREFETCH_CAPACITY = 7
ZOOM = 1.12
BITRATE = 4_000_000
MIN_STEADY_FPS = 29.7
PHASES = ("startup", "steady", "eof_drain")
TIMINGS = {
    "admission_lateness": "admission_lateness_ns",
    "lookahead_hold": "lookahead_hold_ns",
    "ready_to_process": "ready_to_process_ns",
    "pose_smoothing": "smoothing_ns",
    "decode_worker": "decode_worker_ns",
    "decode_bgra_worker": "decode_bgra_worker_ns",
    "rectify_and_plan": "rectify_and_plan_ns",
    "native_warp_wall": "native_warp_wall_ns",
    "upload_submit": "upload_submit_ns",
    "draw_submit": "draw_submit_ns",
    "readback_sync": "readback_ns",
    "mask_and_audit_copy": "mask_and_audit_copy_ns",
    "i420_conversion": "i420_conversion_ns",
    "encoder_pipe_submit": "encoder_pipe_submit_ns",
    "processing_to_submit": "processing_to_submit_ns",
    "admission_to_submit": "admission_to_submit_ns",
}


def verify_sources(reference: Path, parity: Path, library: Path) -> tuple[ReplayDataset, dict]:
    """Reject measured, unapproved, or changed inputs before opening any device."""
    if day3c_gpu.verify_c03(reference) != C03_SEAL:
        raise ValueError("C05 only admits the exact sealed host C03 synthetic clip. C02 calibration has not passed.")
    folder = reference / "fixture"
    metadata = read_json(folder / "metadata.json")
    processing = read_json(reference / "result/processing.json")
    if (metadata["scenario"], metadata["frame_count"], processing["lookahead_frames"],
            processing["crop_zoom"], processing["strength"], processing["frames"]) != (
            "xyz", COUNT, LOOKAHEAD, ZOOM, 1.0, COUNT):
        raise ValueError("C03 fixture or processing profile differs from the C05 reference")
    seal = parity / "SHA256SUMS"
    if day3.digest(seal) != C04_SEAL or seal.read_text() != day3.evidence_manifest(parity):
        raise ValueError("C05 requires the exact sealed Pi C04 V3D evidence")
    report = read_json(parity / "parity.json")
    cases = report["cases"]
    if (report["status"] != "PASS" or report["software_renderer"] is not False
            or not report["renderer"].startswith("V3D ") or report["gates"] != day3c_gpu.GATES
            or report["cpu_reference_manifest_sha256"] != C03_SEAL
            or report["cpu_reference_commit"] != CPU_REVISION or report["git"]["revision"] != GPU_REVISION
            or report["git"]["working_tree_dirty"] or day3.digest(library) != report["native_library_sha256"]
            or {name: case["frames"] for name, case in cases.items() if case["pass"]}
            != dict(stationary=60, x=60, y=60, z=60, xyz=COUNT)
            or cases["xyz"]["source_manifest_sha256"] != C03_SEAL):
        raise ValueError("C04 renderer, lineage, gates, or tested native binary differs from the accepted result")
    config = {"camera": {"width": SIZE[0], "height": SIZE[1], "target_fps": FPS},
              "runtime": {"mode": "synthetic"}}
    return load_replay(folder, config, allow_distorted=True), report


@dataclass(frozen=True)
class InputFrame:
    frame_id: int
    pixels: NDArray[np.uint8]
    deadline_ns: int
    admitted_ns: int
    decode_ns: int
    convert_ns: int
    prepare_ns: int = 0
    paired_pixels: NDArray[np.uint8] | None = None


def pace(decoder, quaternions, emit) -> dict:
    """Release reviewed frame-time poses at CFR deadlines and drain the clipped EOF window."""
    count = len(quaternions)
    smoother = OrientationSmoother(lookahead_frames=LOOKAHEAD, strength=1.0, queue_capacity=LOOKAHEAD + 1)
    pending: deque[InputFrame] = deque()
    iterator = iter(decoder)
    first = next(iterator, None)
    epoch = perf_counter_ns()
    peak, output_count = 0, 0

    def release(plan: SmoothedOrientation, ready_ns: int, ready_id: int, smoothing_ns: int, phase: str) -> None:
        nonlocal output_count
        frame = pending.popleft()
        if plan.frame_id != frame.frame_id or plan.frame_id != output_count:
            raise ValueError("C05 input frame, smoother and output IDs diverged")
        emit(frame, plan, ready_ns, ready_id, smoothing_ns, phase)
        output_count += 1

    decoded = first
    for i, quaternion in enumerate(quaternions):
        if decoded is None:
            raise ValueError(f"Unexpected replay EOF before source frame {i}")
        deadline = epoch + frame_pts_ns(i, FPS)
        remaining = deadline - perf_counter_ns()
        if remaining > 0:
            sleep(remaining / 1e9)
        admitted = perf_counter_ns()
        pending.append(InputFrame(i, decoded.pixels, deadline, admitted, decoded.decode_ns,
                                  decoded.convert_ns, decoded.prepare_ns, decoded.paired_pixels))
        peak = max(peak, len(pending))
        plan = smoother.push(quaternion)
        smoothing_ns = perf_counter_ns() - admitted
        if plan is not None:
            phase = "startup" if plan.frame_id < LOOKAHEAD else "steady"
            release(plan, admitted, i, smoothing_ns, phase)
        decoded = next(iterator, None)
    if decoded is not None:
        raise ValueError("Unexpected extra decoded replay frame")

    drain_start = perf_counter_ns()
    paced_count = output_count
    tail = iter(smoother.drain())
    while pending:
        started = perf_counter_ns()
        plan = next(tail)
        release(plan, drain_start, count - 1, perf_counter_ns() - started, "eof_drain")
    if next(tail, None) is not None:
        raise ValueError("C05 smoother emitted an extra EOF pose")
    drained = perf_counter_ns()
    return {"inputs": count, "outputs": output_count, "paced_outputs": paced_count,
            "eof_drained_frames": output_count - paced_count, "lookahead_peak": peak,
            "pose_queue_peak": smoother.peak_pending, "first_admission_epoch_ns": epoch,
            "eof_ns": drain_start, "eof_pipeline_drain_ns": drained - drain_start}


def rectification_support(rectifier: c03.Rectifier, request: WarpRequest) -> NDArray[np.uint8]:
    if rectifier.support is None:
        return np.full((SIZE[1], SIZE[0]), 255, dtype=np.uint8)
    support = cv2.warpPerspective(rectifier.support, request.output_to_source, SIZE,
                                  flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                  borderMode=cv2.BORDER_CONSTANT)
    return cv2.compare(support, 1.0, cv2.CMP_GE)


class UploadRectifier:
    """Apply the C03 rectification to packed BGRA input for GLES."""

    def __init__(self, rectifier: c03.Rectifier) -> None:
        self.maps = None if rectifier.maps is None else cv2.convertMaps(*rectifier.maps, cv2.CV_16SC2)
        self.support_mask = None
        if rectifier.support is not None and np.any(rectifier.support == 0):
            mask = cv2.compare(rectifier.support, 0, cv2.CMP_GT)
            self.support_mask = cv2.merge((mask, mask, mask, mask))

    def apply(self, pixels: NDArray[np.uint8]) -> NDArray[np.uint8]:
        if self.maps is None:
            return pixels
        rectified = cv2.remap(pixels, *self.maps, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        if self.support_mask is not None:
            cv2.bitwise_and(rectified, self.support_mask, dst=rectified)
        return rectified


class RenderAndSubmit:
    """Retain exact submitted BGRA frames for unpaced audit without CPU comparison or disk I/O."""

    def __init__(self, backend: NativeWarp, encoder: HardwareEncoder, rectifier: c03.Rectifier) -> None:
        self.backend, self.encoder, self.rectifier = backend, encoder, rectifier
        self.upload_rectifier = UploadRectifier(rectifier)
        self.full_rectified_support = rectifier.support is None or bool(np.all(rectifier.support == 1))
        w, h = SIZE
        self.pixels = np.empty((COUNT, h, w, 4), dtype=np.uint8)
        self.geometry = np.empty((COUNT, (h * w + 7) // 8), dtype=np.uint8)
        # Prefault the fixed-size audit arena before starting the 30 fps clock.
        self.pixels.fill(0)
        self.geometry.fill(0)
        self.records: list[dict] = []
        self.poses: list[SmoothedOrientation] = []

    def prepare_upload(self, pixels: NDArray[np.uint8]) -> NDArray[np.uint8]:
        return self.upload_rectifier.apply(pixels)

    def submit(self, stabilized: NDArray[np.uint8], source: InputFrame) -> tuple[int, int]:
        return self.encoder.submit(stabilized)

    def __call__(self, frame: InputFrame, pose: SmoothedOrientation, ready_ns: int, ready_id: int,
                 smoothing_ns: int, phase: str) -> None:
        start = perf_counter_ns()
        index = frame.frame_id
        upload = self.prepare_upload(frame.pixels)
        request = rotation_warp(self.rectifier.calibration, pose.measured, pose.smoothed, zoom=ZOOM)
        prepared = perf_counter_ns()
        raw, timing = self.backend.process(upload, request, frame_id=index)
        warped = perf_counter_ns()
        alpha = cv2.extractChannel(raw, 3)
        geometry = alpha != 0
        if timing.frame_id != index or np.any(geometry & (alpha != 255)):
            raise ValueError(f"C05 GPU returned invalid lineage or nonbinary alpha for frame {index}")
        self.geometry[index] = np.packbits(geometry)
        # A geometric-invalid pixel must have all four bytes zero.
        pixel_words = raw.view(np.uint32).reshape(alpha.shape)
        raw_invalid_black = not np.any(pixel_words[~geometry])
        target = self.pixels[index]
        if self.full_rectified_support:
            # Geometric-valid GPU samples lie in the source image. Full rectified support adds no holes.
            # The offline audit verifies exact equality with the explicit C04 support rule on each frame.
            np.copyto(target, raw)
        else:
            mask = cv2.bitwise_and(alpha, rectification_support(self.rectifier, request))
            # The arena was zeroed before the clock. Masked copy only writes valid pixels.
            cv2.copyTo(raw, mask, target)
        audited = perf_counter_ns()
        conversion_ns, pipe_ns = self.submit(target, frame)
        submitted = perf_counter_ns()
        native = timing.as_dict()
        del native["frame_id"]
        pts = frame_pts_ns(index, FPS)
        self.records.append({
            "frame_id": index, "output_index": self.encoder.submitted - 1, "input_pts_ns": pts,
            "phase": phase, "ready_source_id": ready_id, "deadline_ns": frame.deadline_ns,
            "admission_ns": frame.admitted_ns, "lookahead_ready_ns": ready_ns, "processing_start_ns": start,
            "native_done_ns": warped, "submitted_ns": submitted,
            "nominal_lookahead_ns": frame_pts_ns(ready_id, FPS) - pts,
            "admission_lateness_ns": frame.admitted_ns - frame.deadline_ns,
            "lookahead_hold_ns": ready_ns - frame.admitted_ns,
            "ready_to_process_ns": start - ready_ns, "smoothing_ns": smoothing_ns,
            "decode_worker_ns": frame.decode_ns, "decode_bgra_worker_ns": frame.convert_ns,
            "rectify_and_plan_ns": prepared - start, "native_warp_wall_ns": warped - prepared,
            **native, "mask_and_audit_copy_ns": audited - warped,
            "i420_conversion_ns": conversion_ns, "encoder_pipe_submit_ns": pipe_ns,
            "processing_to_submit_ns": submitted - start, "admission_to_submit_ns": submitted - frame.admitted_ns,
            "raw_invalid_black": raw_invalid_black,
        })
        self.poses.append(pose)


def decoded_pts(path: Path) -> list[int]:
    result = subprocess.run([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_frames", "-show_entries",
        "frame=pts:stream=time_base", "-of", "json", str(path),
    ], check=True, capture_output=True, text=True, timeout=60)
    probe = json.loads(result.stdout)
    tick = Fraction(probe["streams"][0]["time_base"]) * 1_000_000_000
    # Half-up to match the source ledger convention (30 fps never ties at half a ns).
    return [int(tick * int(item["pts"]) + Fraction(1, 2)) for item in probe["frames"]]


def verify_output_pts(records: list[dict], pts: list[int]) -> None:
    if len(pts) != len(records) or any(
        record["output_index"] != i or record["frame_id"] != i or record["input_pts_ns"] != pts[i]
        for i, record in enumerate(records)
    ):
        raise ValueError("C05 decoded output index or PTS differs from the source frame ledger")


def compare(reference: Path, out: Path, renderer: RenderAndSubmit) -> dict:
    """Compare the retained pre-encode bytes to CPU on the sealed C03 frame and pose ledger."""
    fixture, result = reference / "fixture", reference / "result"
    rectifier = renderer.rectifier
    truth = read_json(fixture / "truth.json")
    world = np.asarray(truth["world_rays"])
    zoom = center_zoom(SIZE, ZOOM)
    source = (decode_video(fixture / "raw.mp4", FPS, SIZE), rows(fixture / "frames.csv"),
              rows(result / "orientations.csv"), truth["world_to_camera"], renderer.poses, renderer.records)
    records, total = [], np.zeros(256, dtype=np.int64)
    worst = None
    for i, (raw, frame, cpu_pose, exact, pose, lineage) in enumerate(zip_longest(*source)):
        if any(item is None for item in (raw, frame, cpu_pose, exact, pose, lineage)):
            raise ValueError("C05 audit video, truth and ledger counts differ")
        pts = lineage["input_pts_ns"]
        if (tuple(int(item["frame_id"]) for item in (frame, cpu_pose, lineage)) != (i, i, i)
                or int(frame["container_pts_ns"]) != pts or int(cpu_pose["container_pts_ns"]) != pts
                or int(frame["sensor_timestamp_ns"]) != int(cpu_pose["timestamp_ns"])):
            raise ValueError(f"C05 audit frame or timestamp mismatch at frame {i}")
        measured, smooth = [np.array([float(cpu_pose[f"{name}_{axis}"]) for axis in "wxyz"])
                            for name in ("measured", "smoothed")]
        matrices = [to_rotation_matrix(q) for q in (measured, smooth, pose.measured, pose.smoothed)]
        orientation_delta = max(float(np.max(np.abs(matrices[j] - matrices[j + 2]))) for j in range(2))
        request = rotation_warp(rectifier.calibration, measured, smooth, zoom=ZOOM)
        rectified = rectifier.apply(raw)
        cpu, cpu_mask = rectifier.warp(rectified, request)
        _, cpu_geometry = warp_cpu(rectified, request)
        gpu = renderer.pixels[i]
        gpu_mask = gpu[..., 3] == 255
        gpu_geometry = np.unpackbits(renderer.geometry[i], count=cpu_geometry.size).reshape(cpu_geometry.shape)
        explicit_gpu_mask = (gpu_geometry != 0) & (rectification_support(rectifier, request) != 0)
        mask_matches_c04_support = np.array_equal(gpu_mask, explicit_gpu_mask)
        gpu_color = gpu[..., :3]
        pair = day3c_gpu.Pair(
            cpu, gpu_color, cpu_mask, gpu_mask,
            lineage["raw_invalid_black"] and not np.any(gpu_color[~gpu_mask]) and not np.any(cpu[~cpu_mask]),
            int(np.count_nonzero(cpu_geometry != gpu_geometry)),
        )
        expected_pose = matrices[1] @ matrices[0].T @ np.asarray(exact)
        projected = world @ expected_pose.T @ rectifier.calibration.K.T @ zoom.T
        stats, histogram = day3c_gpu.analyze_pair(pair, projected[:, :2] / projected[:, 2:3])
        total += histogram
        stats["pass"] = stats["pass"] and orientation_delta <= 1e-8 and mask_matches_c04_support
        record = {"frame_id": i, "container_pts_ns": pts, "timestamp_ns": int(cpu_pose["timestamp_ns"]),
                  **stats, "pose_matrix_max_delta": orientation_delta,
                  "mask_matches_explicit_c04_support": mask_matches_c04_support}
        records.append(record)
        if worst is None or (record["maximum"], record["mae"]) > (worst["maximum"], worst["mae"]):
            worst = record
            day3c_gpu.save_worst(out, pair)
    if len(records) != COUNT:
        raise ValueError("C05 did not score all 150 frames")
    write_rows(out / "parity-frames.csv", records[0], (r.values() for r in records))
    n_pixels = sum(r["total_pixels"] for r in records)
    return day3c_gpu.color_statistics(total) | {
        "frames": len(records), "worst_frame": worst,
        "failed_frame_ids": [r["frame_id"] for r in records if not r["pass"]],
        "gates_per_frame": day3c_gpu.GATES | {"pose_matrix_max_delta": 1e-8, "invalid_black": True,
                                                  "mask_matches_explicit_c04_support": True},
        "common_valid_fraction": sum(r["common_valid_pixels"] for r in records) / n_pixels,
        "mask_mismatch_pixels": sum(r["mask_mismatch_pixels"] for r in records),
        "gpu_frames_exact_explicit_support": sum(r["mask_matches_explicit_c04_support"] for r in records),
        "geometric_mismatch_pixels": sum(r["geometric_mismatch_pixels"] for r in records),
        "landmark_max_px": max(r["landmark_max_px"] for r in records),
        "pose_matrix_max_delta": max(r["pose_matrix_max_delta"] for r in records),
    }


@contextmanager
def sealed_evidence(output: Path, *, failure_scope: str = "Pi 4 paced synthetic XYZ replay only"):
    """Keep diagnostics and any completed payloads if device or verification work fails."""
    with staged_directory(output) as out:
        try:
            yield out
        except Exception as error:
            (out / "failure.log").write_text(traceback.format_exc(), encoding="utf-8")
            write_json(out / "metrics.json", {
                "status": "FAIL", "scope": failure_scope,
                "git": profile_git_state(), "error": str(error),
            })
        (out / "SHA256SUMS").write_text(day3.evidence_manifest(out), encoding="utf-8")


def run(reference: Path, parity: Path, library: Path, output: Path) -> dict:
    replay, verified_c04 = verify_sources(reference, parity, library)
    day3c_gpu.check_cpu_revision(CPU_REVISION)
    pi_model = day3.require_pi()
    cv2.setNumThreads(4)
    rectifier = c03.Rectifier(replay.calibration)
    orientations = c03.frame_orientations(replay)
    source = reference / "fixture/raw.mp4"
    health_before = pi_health()
    with sealed_evidence(output) as out, NativeWarp(library, SIZE, require_v3d=True) as backend:
        if backend.renderer != verified_c04["renderer"]:
            raise RuntimeError(f"C05 requires the tested C04 renderer, found {backend.renderer}")
        path = out / "stabilized.mp4"
        encoder = HardwareEncoder(path, SIZE, fps=FPS, bitrate=BITRATE)
        renderer = RenderAndSubmit(backend, encoder, rectifier)
        with ReplayDecoder(source, SIZE, fps=FPS, capacity=PREFETCH_CAPACITY) as decoder, encoder:
            accounting = pace(decoder, orientations.quaternions, renderer)
        completed = perf_counter_ns()
        health_after = pi_health()
        completion = encoder.completion_summary()
        display_pts = decoded_pts(path)
        video = verify_video(path, size=SIZE, fps=FPS, frames=COUNT)
        records = renderer.records
        verify_output_pts(records, display_pts)
        for record, pts, timestamp in zip(records, display_pts, replay.frame_timestamps_ns, strict=True):
            record.update(decoded_output_pts_ns=pts, source_sensor_timestamp_ns=timestamp)
        write_rows(out / "frame-ledger.csv", records[0], (r.values() for r in records))
        if encoder.submitted != COUNT or completion["final_reported_frame_count"] != COUNT:
            raise ValueError("C05 encoder submissions and final progress do not match source count")
        admissions = intervals([r["admission_ns"] for r in records], gap_ns=50_000_000)
        paced = [r["submitted_ns"] for r in records if r["phase"] != "eof_drain"]
        steady = [r["submitted_ns"] for r in records if r["phase"] == "steady"]
        steady_cadence = intervals(steady, gap_ns=50_000_000)
        clip_wall_s = (completed - accounting["first_admission_epoch_ns"]) / 1e9
        comparison = compare(reference, out, renderer)
        accounting.update({
            "decode_expected": COUNT, "output_decoded": len(display_pts), "encoder_submitted": encoder.submitted,
            "encoder_final_progress": completion["final_reported_frame_count"], "dropped_frames": 0,
            "duplicate_frames": 0, "pts_mismatches": 0, "prefetch_peak": decoder.peak,
            "prefetch_capacity": PREFETCH_CAPACITY, "application_encoder_queue_peak": 0,
            "lookahead_capacity": LOOKAHEAD + 1, "loop_transitions": 0,
        })
        gates = {"all_pre_encode_frames_match": not comparison["failed_frame_ids"],
                 "paced_input_and_steady_submission_fps": min(admissions["fps_or_hz"],
                                                              steady_cadence["fps_or_hz"]) >= MIN_STEADY_FPS,
                 "exact_decoded_lineage": True,
                 "queue_accounting": accounting["lookahead_peak"] == accounting["pose_queue_peak"] == LOOKAHEAD + 1
                 and 0 < decoder.peak <= PREFETCH_CAPACITY and accounting["eof_drained_frames"] == LOOKAHEAD}
        report = {
            "status": "PASS" if all(gates.values()) else "FAIL", "scope": "Pi 4 paced synthetic XYZ replay only",
            "c02_calibration": "FAIL; unqualified for measured XYZ", "git": profile_git_state(),
            "sources": {
                "c03_path": str(reference.resolve()), "c03_manifest_sha256": C03_SEAL, "c03_commit": CPU_REVISION,
                "c04_path": str(parity.resolve()), "c04_manifest_sha256": C04_SEAL, "c04_commit": GPU_REVISION,
                "native_library_path": str(library.resolve()),
                "native_library_sha256": verified_c04["native_library_sha256"],
                "pi_regenerated_stationary": {"status": "FAIL", "stationary_rms_px": 0.98684093, "max_px": 0.75,
                                              "stage": "C03 marker self-check before C04 parity"},
            },
            "pi_model": pi_model, "renderer": backend.renderer, "graphics_info": backend.graphics_info,
            "configuration": {"fps": FPS, "size_px": SIZE, "lookahead_frames": LOOKAHEAD, "strength": 1.0,
                              "crop_zoom": ZOOM, "opencv_threads": cv2.getNumThreads(), "hardware_encoder": "h264_v4l2m2m", "bitrate": BITRATE,
                              "i420_backend": encoder.converter.backend, "min_steady_fps": MIN_STEADY_FPS,
                              "imu_to_camera_offset_ns": replay.alignment.imu_to_camera_offset_ns,
                              "camera_clock": replay.alignment.camera.name, "imu_clock": replay.alignment.imu.name,
                              "full_rectified_support": renderer.full_rectified_support},
            "accounting": accounting, "gates": gates, "parity": comparison, "decoded_video": video,
            "capture_devices_opened": [],
            "timing": {
                "clock": "perf_counter_ns; FFmpeg progress separately observed in CLOCK_BOOTTIME",
                "latency_end": "complete I420 packet submission to FFmpeg pipe",
                "source_admission": admissions,
                "paced_submission": intervals(paced, gap_ns=50_000_000), "steady_submission": steady_cadence,
                "clip_to_final_encoded_file_wall_s": clip_wall_s,
                "clip_to_final_encoded_file_fps": len(display_pts) / clip_wall_s,
                "ffmpeg_encoder_and_mux_drain_ms": encoder.drain_ns / 1e6, "ffmpeg_progress": completion,
                "by_phase": {
                    phase: {"samples": len(group), **{name: percentiles_ns(r[field] for r in group)
                                                     for name, field in TIMINGS.items()}}
                    for phase in ("all", *PHASES)
                    for group in [[r for r in records if phase == "all" or r["phase"] == phase]]
                },
            },
            "pi_health_before": health_before, "pi_health_after": health_after,
        }
        write_json(out / "metrics.json", report)
    return read_json(output / "metrics.json")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path, help="Full audited C03 synthetic bundle")
    parser.add_argument("--parity", required=True, type=Path, help="Full accepted Pi C04 V3D bundle")
    parser.add_argument("--library", required=True, type=Path, help="Exact C04 native V3D library")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run(args.reference, args.parity, args.library, args.output)
    if "error" in result:
        print(f"C05 FAIL | {result['error']} | {args.output}")
    else:
        print(f"C05 {result['status']} | {result['renderer']} | "
              f"{result['accounting']['output_decoded']} frames | {args.output}")
    if result["status"] != "PASS":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
