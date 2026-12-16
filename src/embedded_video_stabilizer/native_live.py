"""Staged operator-only GPU verification, paired quality evaluation and HDMI roll demo."""

import argparse
from contextlib import nullcontext
from itertools import pairwise, zip_longest
import json
from pathlib import Path
import shutil
import subprocess

import cv2
import numpy as np

from embedded_video_stabilizer import day3, day3b, live_roll as live, native_screening, native_timing, preview_continuation
from embedded_video_stabilizer import temporary_rig as roll
from embedded_video_stabilizer.imu.mpu6050 import GYRO_RAD_S_PER_LSB
from embedded_video_stabilizer.live_roll_media import PairedOutput, comparison
from embedded_video_stabilizer.recording import decode_video, frame_pts_ns, read_json, rows, software_writer, write_json, write_rows
from embedded_video_stabilizer.stab.warp import CenteredRollWarp, WarpRequest, warp_cpu

APPROVED_TIMING_MANIFEST = "8a7b7e4554e48604f97f7ca5190089cda0d36de052aa5a0dd10c0c0b676492f8"
APPROVED_TIMING_REVISION = "66d583455e172a082f88d7b040ac2488eb6d7015"
OFFSET_NS = -3_000_000
PROTOCOL = "native-gpu-paired-roll-v1"
RUNS = {
    "calibration": "calibration-retry-20261215T145325Z", "fit": "fit-retry-20261215T145325Z",
    "evaluation": "evaluation-retry-20261215T150929Z", "reference": "offline-retry-20261215T150929Z",
}
PRIOR = {"baseline": None, "reference": "baseline", "motion": "reference", "verify-motion": "motion",
         "quality": "verify-motion", "evaluate": "quality", "preview-stationary": "evaluate",
         "demo": "preview-stationary", "evaluate-demo": "demo"}
OFFLINE = ("audit", "verify-motion", "evaluate", "evaluate-demo")
MOVING = ("motion", "quality", "demo")
HDMI = ("preview-stationary", "demo")


def approved_inputs(workset: Path, confirmed: Path, timing: Path) -> tuple[dict, dict, dict]:
    """Validate the actual operator-adjudicated artifact and every predecessor seal."""
    phase_a = day3b.load_evidence(workset, RUNS)
    if phase_a.manifests["fit"] != live.FIT_MANIFEST:
        raise ValueError("Native GPU workloads require the immutable accepted Phase 3A fit")
    screened = native_screening.verified_inputs(confirmed, phase_a.fit)
    context = native_timing.Context(phase_a.fit, screened | {
        "phase3a_fit_manifest_sha256": live.FIT_MANIFEST,
        "camera_signature": phase_a.fit["camera_signature"], "protocol": native_timing.PROTOCOL,
    }, timing)
    qual, digest, experiment = context.sealed("qualification", "native-time-qualify")
    if digest != APPROVED_TIMING_MANIFEST or experiment["git"]["revision"] != APPROVED_TIMING_REVISION:
        raise day3.Blocked("Required Technical Lead-approved raw timing qualification")
    candidate, frozen_hash = native_timing.require_frozen(context)
    for role in native_timing.ROLES[:2]:
        native_timing.checked_analysis(context, role)
    holdout, holdout_hash, held_ex = native_timing.load_capture(context, "holdout")
    first, _, first_ex = native_timing.load_capture(context, "estimate-a")
    validation = read_json(qual / "timing-fit.json")
    artifact = read_json(qual / "qualification.json")
    if (candidate["offset_ns"] != OFFSET_NS or candidate["reference_axis_in_imu"] != phase_a.fit["axis_in_imu"]
            or candidate["capture_identity"]["capture_revision"] != APPROVED_TIMING_REVISION
            or first_ex["inputs"]["predecessor_manifest_sha256"] is not None
            or first.metadata["session"] != candidate["capture_sessions"][0]
            or held_ex["inputs"]["predecessor_manifest_sha256"] != frozen_hash
            or holdout.metadata["session"] in candidate["capture_sessions"]
            or native_timing.capture_identity(held_ex) != candidate["capture_identity"]
            or validation["capture_manifest_sha256"] != holdout_hash
            or validation["capture_session"] != holdout.metadata["session"]
            or validation["role"] != "holdout" or validation["acceptance"] != "PASS"
            or validation["frozen_offset_ns"] != OFFSET_NS or artifact["acceptance"] != "PASS"
            or artifact["provenance"] != context.inputs or artifact["frozen_manifest_sha256"] != frozen_hash
            or artifact["candidate"] != candidate or artifact["independent_validation"] != validation):
        raise ValueError("Raw timing qualification is inconsistent with the frozen evidence chain")
    known = {"estimate-a": candidate["capture_manifest_sha256"][0], "estimate-b": candidate["capture_manifest_sha256"][1],
             "estimate-a-fit": candidate["estimate_manifest_sha256"][0], "estimate-b-fit": candidate["estimate_manifest_sha256"][1],
             "frozen": frozen_hash, "holdout": holdout_hash, "qualification": digest}
    report = {"acceptance": "PASS", "qualification_manifests": known,
              "qualification_payloads": sum(len((timing / name / "SHA256SUMS").read_text().splitlines()) for name in known),
              "phase3a_manifests": phase_a.manifests, "qualification": artifact}
    run = screened | {"phase3a_fit_manifest_sha256": live.FIT_MANIFEST, "raw_qualification_manifest_sha256": digest,
                      "frozen_candidate_manifest_sha256": frozen_hash, "offset_ns": OFFSET_NS,
                      "axis_in_imu": phase_a.fit["axis_in_imu"], "camera_signature": phase_a.fit["camera_signature"],
                      "fps": roll.FPS, "imu_hz": 200, "imu_gap_ns": roll.IMU_GAP_NS, "lookahead": roll.LOOKAHEAD_FRAMES,
                      "strength": roll.SMOOTHING_STRENGTH, "zoom": roll.CROP_ZOOM, "protocol": PROTOCOL,
                      "raw_encoder": candidate["capture_identity"]["raw_encoder"]}
    return phase_a.fit | {"offset_ns": OFFSET_NS}, run, report


def prior_stage(suite: Path, stage: str, context: dict, *, preview_anchor: str | None = None) -> str | None:
    if stage == "preview-stationary" and preview_anchor is not None:
        return preview_anchor
    previous = PRIOR[stage]
    if previous is None:
        return None
    parent = prior_stage(suite, previous, context, preview_anchor=preview_anchor)
    path = suite / previous
    digest = day3.checked_evidence(path, f"native-gpu-{previous}", current_revision=True)
    inputs = read_json(path / "experiment.json")["inputs"]
    requires_approval = previous in MOVING or (previous == "preview-stationary" and preview_anchor is not None)
    if (inputs["context"] != context or inputs["prior_manifest_sha256"] != parent or inputs["stage"] != previous
            or (previous not in OFFLINE and inputs.get("operator_ready") is not True)
            or (requires_approval and inputs.get("approved_predecessor_sha256") != parent)):
        raise ValueError(f"Unexpected workload or predecessor in {previous}")
    return digest


def require_library(path: Path, digest: str) -> None:
    if day3.digest(path) != digest:
        raise ValueError(f"Use the screened native binary: {path}")


def compare_controls(baseline: dict, tapped: dict) -> dict:
    fps_delta = tapped["steady_processing_fps"]-baseline["steady_processing_fps"]
    baseline_imu, tapped_imu = baseline["imu"], tapped["imu"]
    interval_delta = tapped_imu["max_interval_ms"]-baseline_imu["max_interval_ms"]
    imu_rate_delta = tapped_imu["fps_or_hz"]-baseline_imu["fps_or_hz"]
    key = "sensor_to_gpu_done_ns"
    latency_delta = (tapped["timing_by_phase"]["stream"]["timing"][key]["p95_ms"]
                     - baseline["timing_by_phase"]["stream"]["timing"][key]["p95_ms"])
    return {"gpu_fps_delta": fps_delta, "active_imu_hz_delta": imu_rate_delta,
            "active_imu_max_interval_delta_ms": interval_delta, "stream_sensor_to_gpu_p95_delta_ms": latency_delta,
            "rss_delta_kib": tapped["peak_process_rss_kib"]-baseline["peak_process_rss_kib"],
            "material_difference_observed": (
                abs(fps_delta) > .3 or abs(imu_rate_delta) > 2 or abs(interval_delta) > 1 or abs(latency_delta) > 10
            ), "scope": "Separate stationary runs, 600 frames each, with and without paired I420 retention"}


def live_capture(target: Path, stage: str, fit: dict, library: Path, imu_library: Path) -> dict:
    frames = roll.SECONDS * roll.FPS
    tap = None if stage == "baseline" else PairedOutput(
        roll.SIZE, frames, roll.FPS, preview=target / "preview.log" if stage in HDMI else None,
    )
    paired_report = None
    try:
        with (tap if tap is not None else nullcontext()):
            metrics = live.execute(
                target, "roll" if stage in MOVING else "stationary", fit, library,
                processed_output=tap, check_output=tap.check if tap is not None else None,
                gpu_dispatch="worker", native_imu_library=imu_library, matched_optical_workload=True,
            )
            if tap is not None and metrics["acceptance"] != "PASS":
                tap.cancel.set()
    finally:
        if tap is not None:
            paired_report = tap.report(target)
            write_json(target / "paired-output.json", paired_report)
    if metrics["acceptance"] != "PASS":
        return metrics
    summary = {"acceptance": "PASS", "processing_fps": metrics["steady_processing_fps"],
               "imu_max_interval_ms": metrics["imu"]["max_interval_ms"], "offset_ns": OFFSET_NS,
               "frames": metrics["gpu_completed_frames"], "preview": stage in HDMI}
    if tap is not None and (len(tap.records) != frames or tap.overflow_id is not None or tap.failure is not None):
        raise ValueError("Paired output is incomplete")
    if tap is not None and tap.preview is not None:
        assert paired_report is not None
        preview = paired_report["preview"]
        summary["preview_frames_sent"] = preview["fully_written"]
        summary["preview_frames_dropped"] = preview["dropped"]
        if (preview["pipe_failed"] or not preview["complete_accounting"] or preview["offered"] != frames
                or preview["failed_frames"] or preview["partial_failed_bytes"]):
            return summary | {"acceptance": "FAIL", "reason": "HDMI pipe failed or frame/byte reconciliation failed"}
        if preview["fully_written"] < .9*frames:
            return summary | {"acceptance": "FAIL", "reason": "HDMI pipe sent less than 90% of the paired frames"}
    if stage == "reference":
        overhead = compare_controls(read_json(target.parent / "baseline/metrics.json"), metrics)
        write_json(target / "control-comparison.json", overhead)
        summary["control_comparison"] = overhead
    if stage in MOVING:
        assert tap is not None
        post = live.ThermalMonitor(target / "post-capture-thermal.csv")
        with post:
            tap.encode(target, roll.roll_config()["encode"]["bitrate_bps"], post.check)
        post.check()
    return summary


def checked_pairs(source: Path) -> tuple[list[dict], list[float]]:
    names = ("camera.csv", "decisions.csv", "paired-frames.csv", "raw-encoder-input.csv", "stabilized-encoder-input.csv")
    pairs = []
    invalid = []
    for i, joined in enumerate(zip_longest(*(rows(source / name) for name in names))):
        if any(row is None or int(row["frame_id"]) != i for row in joined):
            raise ValueError("Missing, duplicated or misaligned camera, GPU, pair or encoder frame ID")
        camera, gpu, pair, raw, stabilized = joined
        pts = frame_pts_ns(i, roll.FPS)
        if (camera["status"] != "queued" or gpu["status"] != "stabilized"
                or any(camera[k] != pair[k] for k in ("sensor_ns", "observed_ns"))
                or gpu["gpu_done_ns"] != pair["gpu_done_ns"]
                or any(int(row["container_pts_ns"]) != pts for row in (pair, raw, stabilized))
                or not int(pair["gpu_done_ns"]) <= int(pair["enqueued_ns"]) <= int(pair["converted_ns"])
                or any(int(entry["submit_start_ns"]) < int(pair["converted_ns"])
                       or int(entry["submit_end_ns"]) < int(entry["submit_start_ns"]) for entry in (raw, stabilized))):
            raise ValueError("Synchronized pair timing or original source lineage disagrees")
        fraction = float(gpu["invalid_fraction"])
        if not 0 <= fraction <= .05:
            raise ValueError("Paired frame has invalid GPU area outside acceptance")
        invalid.append(fraction)
        pairs.append(pair)
    if len(pairs) != roll.SECONDS * roll.FPS:
        raise ValueError("Expected all 600 synchronized pairs")
    return pairs, invalid


def motion_check(source: Path, target: Path, fit: dict) -> dict:
    pairs, _ = checked_pairs(source)
    camera = tuple(int(row["sensor_ns"]) for row in pairs)
    if any(not 0 < b-a <= roll.FRAME_GAP_NS for a, b in pairwise(camera)):
        raise ValueError("Native GPU camera interval cannot support visual timing")
    camera_rows = list(rows(source / "camera.csv"))
    configuration = read_json(source / "camera-configuration.json")
    signature = fit["camera_signature"]
    cues = {int(row["frame_id"]): row["cue"] for row in camera_rows if row["cue"]}
    if (cues != {4*roll.FPS: "BEGIN_GENTLE_ROLL", 16*roll.FPS: "STOP_MOTION"}
            or roll.stream_signature(configuration["rotation_deg"], configuration, camera_rows[0]["scaler_crop"]) != signature
            or any(row["scaler_crop"] != signature["scaler_crop"] for row in camera_rows)):
        raise ValueError("Native GPU timing requires the recorded 4/12/4 cues and the approved camera signature")
    imu = list(rows(source / "imu.csv"))
    stamps = tuple(int(row["ready_ns"]) for row in imu)
    if any(int(row["sample_id"]) != i or row["status"] != "queued"
           or not stamps[i] <= int(row["read_start_ns"]) <= int(row["read_complete_ns"]) for i, row in enumerate(imu)):
        raise ValueError("Native GPU IMU lineage or timestamps do not support timing verification")
    counts = np.array([[int(row[f"g{a}_raw"]) for a in "xyz"] for row in imu])
    rates = np.array([[float(row[f"g{a}_rad_s"]) for a in "xyz"] for row in imu])
    if ((counts <= -32768) | (counts >= 32767)).any() or not np.allclose(
            rates, counts*GYRO_RAD_S_PER_LSB, rtol=0, atol=1e-12):
        raise ValueError("Native GPU holdout has gyro clipping or scale errors")
    bias = read_json(source / "bias.json")
    native_screening.check_bias(imu, bias, camera[0])
    spans = roll.imu_sections(stamps, [row["status"] for row in imu])
    take = roll.Take(source, {}, camera, stamps, rates, spans, np.asarray(bias["gyro_bias_rad_s"]))
    angles = np.asarray([angle for angle, _ in roll.motion_stream(decode_video(source / "raw.mp4", roll.FPS, roll.SIZE))])
    report, curve = native_timing.estimate(take, angles, np.asarray(fit["axis_in_imu"]), OFFSET_NS)
    if report["active_imu_gap_count"]:
        report["failed_gates"].append("matched optical window has an active IMU discontinuity")
        report["acceptance"] = "FAIL"
    write_rows(target / "offset-curve.csv", ("offset_ns", "signed_correlation"), curve)
    write_json(target / "timing-fit.json", report)
    return report


def evaluate(source: Path, target: Path, fit: dict) -> dict:
    pairs, invalid = checked_pairs(source)
    timing = motion_check(source, target, fit)
    geometry = CenteredRollWarp(roll.SIZE, roll.CROP_ZOOM)
    crop = WarpRequest(roll.SIZE, geometry.zoom)
    with software_writer(target / "raw_same_crop.mp4", roll.FPS, roll.SIZE) as raw_writer, \
            software_writer(target / "comparison.mp4", roll.FPS, (2*roll.SIZE[0], roll.SIZE[1])) as comparison_writer:
        raw = decode_video(source / "raw.mp4", roll.FPS, roll.SIZE)
        stabilized = decode_video(source / "stabilized.mp4", roll.FPS, roll.SIZE)
        for raw_frame, gpu_frame, _ in zip(raw, stabilized, pairs, strict=True):
            cropped, _ = warp_cpu(raw_frame, crop)
            raw_writer.write(cropped)
            comparison_writer.write(comparison(cropped, gpu_frame, same_crop=True))
    # The right panel and the measured stabilized signal come from the recorded live GPU frames.
    raw_cropped = (warp_cpu(frame, crop)[0] for frame in decode_video(source / "raw.mp4", roll.FPS, roll.SIZE))
    gpu = decode_video(source / "stabilized.mp4", roll.FPS, roll.SIZE)
    measured = [np.asarray(list(roll.motion_stream(video))) for video in (raw_cropped, gpu)]
    if any(len(signal) != len(pairs) for signal in measured):
        raise ValueError("Decoded visual pair count differs from the sealed frame ledger")
    for name, size in (("raw_same_crop.mp4", roll.SIZE), ("comparison.mp4", (2*roll.SIZE[0], roll.SIZE[1]))):
        if sum(1 for _ in decode_video(target / name, roll.FPS, size)) != len(pairs):
            raise ValueError(f"Derived video frame count differs from paired source: {name}")
    quality = roll.visual_quality(measured, invalid)
    if timing["acceptance"] != "PASS":
        quality["failed_gates"].append("this moving take did not validate the frozen offset")
        quality["acceptance"] = "FAIL"
    result = quality | {"frames": len(pairs), "frozen_offset_ns": OFFSET_NS, "crop_zoom": roll.CROP_ZOOM,
                        "source_stage": source.name, "stabilized_source": "live GPU readback, encoded after capture",
                        "timing": timing}
    write_json(target / "metrics.json", result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("audit", "preview-review", *PRIOR))
    for name in ("workset", "confirmed", "timing", "suite"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--library", type=Path)
    parser.add_argument("--imu-library", type=Path)
    parser.add_argument("--approve-sha256", help="Technical Lead-reviewed digest of the preceding sealed stage")
    parser.add_argument("--accepted-headless", type=Path, help="immutable accepted headless suite at 3bc8010")
    parser.add_argument("--approve-preview-scope", help="Technical Lead-reviewed scope digest from preview-review")
    args = parser.parse_args()
    try:
        inputs_roots = (args.workset, args.confirmed, args.timing, args.accepted_headless)
        if any(args.suite.resolve().is_relative_to(source.resolve()) for source in inputs_roots if source is not None):
            raise ValueError("Choose a fresh output root outside the approved evidence")
        fit, context, audit = approved_inputs(args.workset, args.confirmed, args.timing)
        stage = args.stage
        if stage == "audit":
            args.suite.mkdir(parents=True, exist_ok=False)
            write_json(args.suite / "audit.json", audit)
            print("PASS native timing provenance")
            return 0
        preview_anchor = None
        if args.accepted_headless is not None or args.approve_preview_scope is not None or stage == "preview-review":
            if args.accepted_headless is None or stage not in preview_continuation.CONTINUATION_STAGES:
                raise day3.Blocked("Cross-revision continuation requires the accepted headless suite and an HDMI stage")
            review = preview_continuation.review(args.accepted_headless, context)
            if stage == "preview-review":
                print(json.dumps(review, indent=2), flush=True)
                return 0
            if review["preview_scope_sha256"] != args.approve_preview_scope:
                raise day3.Blocked("Supply the Technical Lead-approved preview scope digest")
            preview_anchor = review["accepted_evaluation_manifest_sha256"]
            context |= {"preview_continuation": review}
        predecessor = (prior_stage(args.suite, stage, context, preview_anchor=preview_anchor)
                       if preview_anchor is not None else prior_stage(args.suite, stage, context))
        inputs = {"context": context, "stage": stage, "prior_manifest_sha256": predecessor}
        if stage in OFFLINE:
            cv2.setNumThreads(1)
            source = args.suite / PRIOR[stage]
            if stage == "verify-motion":
                def action(target):
                    return motion_check(source, target, fit)
            else:
                def action(target):
                    return evaluate(source, target, fit)
        else:
            requires_approval = stage in MOVING or (stage == "preview-stationary" and preview_anchor is not None)
            if requires_approval and args.approve_sha256 != predecessor:
                raise day3.Blocked("This stage requires explicit Technical Lead approval of the prior manifest digest")
            if args.library is None or args.imu_library is None:
                raise ValueError("Provide both previously screened native libraries")
            require_library(args.library, context["screening_gpu_sha256"])
            require_library(args.imu_library, context["native_imu_sha256"])
            day3.require_pi()
            if stage in HDMI and not shutil.which("ffplay"):
                raise day3.Blocked("HDMI requires the existing FFplay SDL KMSDRM executable")
            if stage in MOVING:
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg or not shutil.which("ffprobe"):
                    raise day3.Blocked("Paired media requires Pi FFmpeg and FFprobe")
                require_library(Path(ffmpeg), context["raw_encoder"]["ffmpeg_sha256"])
            if (args.suite / stage).exists():
                raise day3.Blocked("Choose a fresh evidence path; do not replace a sealed trial")
            phases = ("Hold stationary for 4 seconds, roll with variable cadence for 12 seconds, then hold still for 4 seconds."
                      if stage in MOVING else "Hold stationary throughout startup bias and all 600 frames.")
            day3.require_ready(f"{live.LABEL} / {stage}. Confirm Technical Lead review.",
                               "About 2 seconds for bias and 20 seconds of live capture. Moving runs encode after capture.", phases)
            inputs["operator_ready"] = True
            inputs["approved_predecessor_sha256"] = args.approve_sha256 if requires_approval else None

            def action(target):
                return live_capture(target, stage, fit, args.library, args.imu_library)

        status = day3.run_experiment(args.suite / stage, f"native-gpu-{stage}", action, inputs=inputs)
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
