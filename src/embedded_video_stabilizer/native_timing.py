"""Operator-only raw-capture qualification of native MPU6050 roll timing."""

import argparse
from dataclasses import dataclass
from itertools import pairwise
import os
from pathlib import Path
from shutil import which

import cv2
import numpy as np

from embedded_video_stabilizer import day3, day3b, native_screening, temporary_rig as roll
from embedded_video_stabilizer.live_roll import FIT_MANIFEST, ThermalMonitor
from embedded_video_stabilizer.imu.mpu6050 import GYRO_RAD_S_PER_LSB
from embedded_video_stabilizer.recording import decode_video, read_json, rows, write_json, write_rows

PROTOCOL = "native-roll-timing-v1"
CAPTURE_LABEL = "experimental_native_timing_raw_capture"
ROLES = ("estimate-a", "estimate-b", "holdout")
MIN_SUPPORT = 0.90
MAX_AXIS_DEG = 10
MAX_REPEAT_NS = 5_000_000
MAX_SENSITIVITY_WIDTH_NS = 30_000_000
NEAR_DELTA = .005
MIN_CORRELATION = .75


@dataclass(frozen=True)
class Context:
    reference: dict
    inputs: dict
    suite: Path

    def sealed(self, name: str, command: str) -> tuple[Path, str, dict]:
        path = self.suite / name
        digest = day3.checked_evidence(path, command)
        ex = read_json(path / "experiment.json")
        if ex["inputs"]["qualification_context"] != self.inputs:
            raise ValueError(f"Qualification provenance mismatch in {name}")
        return path, digest, ex


def estimate(take: roll.Take, angles: np.ndarray, axis: np.ndarray, frozen_ns: int | None = None) -> tuple[dict, list]:
    """Measure signed correlation on fixed-axis gyro with one continuous common window."""
    if axis.shape != (3,) or not np.isfinite(axis).all() or not np.isclose(np.linalg.norm(axis), 1):
        raise ValueError("Reference roll axis must be a finite signed unit vector")
    if len(angles) != len(take.frame_times):
        raise ValueError("Visual angles must retain camera frame lineage")
    left, right, a, b = roll.covered_section(take, roll.OFFSET_RANGE_NS, 0)
    base = take.frame_times[left]
    x = (np.asarray(take.imu_times[a:b], dtype=np.int64)-base)*1e-9
    y = (np.asarray(take.frame_times[left:right], dtype=np.int64)-base)*1e-9
    rates = take.rates[a:b]-take.bias
    _, singular, axes = np.linalg.svd(rates, full_matrices=False)
    energy = float(singular[0]**2/max(1e-30, singular @ singular))
    dot = float(axes[0] @ axis)
    axis_error = float(np.degrees(np.arccos(np.clip(abs(dot), 0, 1))))
    projected = rates @ axis
    rate_peak = float(np.degrees(np.max(np.abs(projected))))
    image_rate = -angles[left+1:right]/np.diff(y)
    valid = np.isfinite(image_rate)
    optical_std = float(np.degrees(image_rate[valid].std())) if valid.any() else 0.0
    support = (right-left)/len(take.frame_times)
    # The absolute peak catches a reversed reference before applying the positive-sign gate.
    failed = []
    if support < MIN_SUPPORT or left > 4*roll.FPS or right <= 16*roll.FPS:
        failed.append("continuous coverage must include the complete roll phase and at least 90% of frames")
    if energy < .80 or axis_error > MAX_AXIS_DEG or rate_peak < 4:
        failed.append("dominant axis, fixed-axis excitation or axis agreement")
    if valid.mean() < .75 or optical_std < 2:
        failed.append("optical tracking or motion excitation")
    curve = []
    report = {
        "frame_range_inclusive": [left, right-1], "frame_support_fraction": support,
        "excluded_frame_count": len(take.frame_times)-(right-left),
        "imu_max_interval_ns": max(np.diff(take.imu_times[a:b]).tolist()),
        "valid_pair_fraction": float(valid.mean()), "valid_pairs": int(valid.sum()),
        "reference_axis_in_imu": axis.tolist(), "axis_diagnostic_svd_vector": axes[0].tolist(),
        "axis_diagnostic_svd_dot": dot, "axis_discrepancy_deg_modulo_sign": axis_error,
        "dominant_energy_fraction": energy, "projected_peak_deg_s": rate_peak,
        "projected_rms_deg_s": float(np.degrees(np.sqrt(np.mean(projected**2)))),
        "active_imu_gap_count": sum(
            b-a >= roll.IMU_GAP_NS and a < take.frame_times[-1] and b > take.frame_times[0]
            for a, b in pairwise(take.imu_times)
        ),
        "image_rate_std_deg_s": optical_std, "phase3a_reference_offset_ns": -1_000_000,
    }
    if valid.sum() >= 2:
        candidates, scores = roll.signed_offset_curve(x, y, projected, image_rate)
        curve = [(int(offset), score) for offset, score in zip(candidates, scores)]
        absolute = np.abs(scores)
        best = int(absolute.argmax())
        peak = float(scores[best])
        offset = int(candidates[best])
        distant = np.abs(candidates-offset) >= 75_000_000
        separation = float(absolute[best]-absolute[distant].max())
        nearby = candidates[np.asarray(scores) >= peak-NEAR_DELTA]
        sensitivity = [int(nearby[0]), int(nearby[-1])] if peak > 0 and len(nearby) else None
        report.update(
            offset_ns=offset, signed_peak_correlation=peak, peak_separation=separation,
            sensitivity_range_ns=sensitivity, offset_delta_from_phase3a_ns=offset+1_000_000,
            phase3a_reference_score=dict(curve)[-1_000_000],
        )
        if best in (0, len(scores)-1) or peak < MIN_CORRELATION:
            failed.append("boundary, weak or negative signed peak")
        if separation < .012:
            failed.append("ambiguous offset separated by at least 75 ms")
        if sensitivity is None or sensitivity[1]-sensitivity[0] > MAX_SENSITIVITY_WIDTH_NS:
            failed.append("peak sensitivity wider than 30 ms")
        if frozen_ns is not None:
            frozen_score = dict(curve).get(frozen_ns)
            report.update(frozen_offset_ns=frozen_ns, frozen_score=frozen_score)
            if (frozen_score is None or frozen_score < MIN_CORRELATION or peak-frozen_score > NEAR_DELTA
                    or abs(offset-frozen_ns) > MAX_REPEAT_NS):
                failed.append("independent take rejects frozen offset")
    report.update(acceptance="FAIL" if failed else "PASS", failed_gates=failed)
    return report, curve


def require_frozen(ctx: Context) -> tuple[dict, str]:
    path, digest, _ = ctx.sealed("frozen", "native-time-freeze")
    received = read_json(path / "candidate.json")
    if received != build_candidate(ctx):
        raise ValueError("Frozen candidate differs from sealed independent estimates")
    return received, digest


def record(ctx: Context, target: Path, library: Path, role: str, predecessor: str | None) -> dict:
    inputs = ctx.inputs | {"role": role, "predecessor_manifest_sha256": predecessor}
    monitor = ThermalMonitor(target / "thermal.csv")
    with monitor:
        result = roll.capture_into(
            target, "calibration", 0, expected_camera=ctx.reference["camera_signature"], provenance=inputs,
            native_library=library, capture_label=CAPTURE_LABEL, check_health=monitor.check, stop=monitor.stop,
        )
    monitor.check()
    return {"health": monitor.summary(), "frames": result["frames"], "bias": result["bias"]}


def load_capture(ctx: Context, role: str) -> tuple[roll.Take, str, dict]:
    path, digest, ex = ctx.sealed(role, f"native-time-{role}")
    take = roll.read_take(path, "calibration", capture_label=CAPTURE_LABEL)
    expected = ctx.inputs | {"role": role, "predecessor_manifest_sha256": ex["inputs"].get("predecessor_manifest_sha256")}
    if (roll.camera_signature(take) != ctx.reference["camera_signature"]
            or take.metadata["day3"] != expected
            or take.metadata["camera"]["rotation_deg"] != 0
            or take.metadata["camera"]["active_transform"] != {"hflip": 0, "vflip": 0, "transpose": 0}
            or take.metadata["native_imu_fifo"]["overflow"] or take.metadata["imu_queue_dropped"]):
        raise ValueError("Native capture provenance, camera signature or FIFO evidence differs")
    imu_rows = list(rows(path / "imu.csv"))
    counts = np.array([[int(row[f"g{axis}_raw"]) for axis in "xyz"] for row in imu_rows])
    if np.any((counts <= -32768) | (counts >= 32767)) or not np.allclose(
        counts*GYRO_RAD_S_PER_LSB, take.rates, rtol=0, atol=1e-12
    ):
        raise ValueError("Clipped gyro observation or inconsistent raw scale in qualification recording")
    native_screening.check_bias(imu_rows, take.metadata["bias"], take.frame_times[0])
    return take, digest, ex


def capture_identity(experiment: dict) -> dict:
    revision = experiment["git"]["revision"]
    if not revision or experiment["git"]["working_tree_dirty"] or not experiment["inputs"]["operator_ready"]:
        raise ValueError("Capture requires a clean revision and recorded operator readiness")
    return {"capture_revision": revision, "raw_encoder": experiment["inputs"]["raw_encoder"]}


def analyze(ctx: Context, target: Path, role: str, frozen: tuple[dict, str] | None = None) -> dict:
    take, digest, ex = load_capture(ctx, role)
    if frozen is not None and ex["inputs"]["predecessor_manifest_sha256"] != frozen[1]:
        raise ValueError("Held-out recording predates the selected candidate or references another candidate")
    cv2.setNumThreads(1)
    observations = list(roll.motion_stream(decode_video(take.path / "raw.mp4", roll.FPS, roll.SIZE)))
    angles = np.asarray([angle for angle, _ in observations])
    summary, curve = estimate(take, angles, np.asarray(ctx.reference["axis_in_imu"]),
                              frozen[0]["offset_ns"] if frozen else None)
    report = summary | {"capture_manifest_sha256": digest, "capture_session": take.metadata["session"], "role": role,
                        "capture_identity": capture_identity(ex)}
    write_rows(target / "offset-curve.csv", ("offset_ns", "signed_correlation"), curve)
    write_json(target / "timing-fit.json", report)
    return report


def checked_analysis(ctx: Context, role: str) -> tuple[dict, str, dict, dict]:
    directory, digest, _ = ctx.sealed(f"{role}-fit", "native-time-estimate")
    take, capture_hash, ex = load_capture(ctx, role)
    result = read_json(directory / "timing-fit.json")
    if (result["acceptance"] != "PASS" or result["role"] != role or result["capture_manifest_sha256"] != capture_hash
            or result["capture_session"] != take.metadata["session"] or result["capture_identity"] != capture_identity(ex)):
        raise ValueError("Estimate refers to other capture evidence")
    scores = {int(row["offset_ns"]): float(row["signed_correlation"]) for row in rows(directory / "offset-curve.csv")}
    return result, digest, ex, scores


def build_candidate(ctx: Context) -> dict:
    first, first_hash, _, scores_a = checked_analysis(ctx, "estimate-a")
    second, second_hash, ex, scores_b = checked_analysis(ctx, "estimate-b")
    a, b = first["offset_ns"], second["offset_ns"]
    if (first["capture_session"] == second["capture_session"] or ex["inputs"]["predecessor_manifest_sha256"] != first_hash
            or first["capture_identity"] != second["capture_identity"] or abs(a-b) > MAX_REPEAT_NS):
        raise ValueError("Independent estimates fail the 5 ms repeatability or recording order gate")
    # Midpoint on the 1 ms grid, with exact ties resolved toward the lower grid point.
    step = roll.OFFSET_STEP_NS
    offset = ((a+b+step-1)//(2*step))*step
    if any(scores[offset] < MIN_CORRELATION or result["signed_peak_correlation"]-scores[offset] > NEAR_DELTA
           for result, scores in ((first, scores_a), (second, scores_b))):
        raise ValueError("Midpoint lies outside the near-peak scores of either independent estimate")
    return {
        "offset_ns": offset, "method": "rounded midpoint of independent fixed-axis estimates",
        "reference_axis_in_imu": ctx.reference["axis_in_imu"],
        "estimate_offsets_ns": [a, b], "sensitivity_ranges_ns": [r["sensitivity_range_ns"] for r in (first, second)],
        "sensitivity_interpretation": "correlation drops of at most 0.005, not statistical confidence intervals",
        "estimate_manifest_sha256": [first_hash, second_hash],
        "capture_manifest_sha256": [r["capture_manifest_sha256"] for r in (first, second)],
        "capture_sessions": [r["capture_session"] for r in (first, second)],
        "capture_identity": first["capture_identity"],
    }


def qualify(ctx: Context, target: Path) -> dict:
    frozen = require_frozen(ctx)
    take, _, experiment = load_capture(ctx, "holdout")
    if (take.metadata["session"] in frozen[0]["capture_sessions"]
            or capture_identity(experiment) != frozen[0]["capture_identity"]):
        raise ValueError("Held-out capture must be independent and use the matched capture workload")
    validation = analyze(ctx, target, "holdout", frozen)
    artifact = {
        "protocol": PROTOCOL, "acceptance": validation["acceptance"],
        "scope": "native raw H.264 workload temporal qualification",
        "live_motion_authorization": "pending technical lead approval and matched live GPU verification",
        "provenance": ctx.inputs,
        "frozen_manifest_sha256": frozen[1], "candidate": frozen[0], "independent_validation": validation,
    }
    write_json(target / "qualification.json", artifact)
    return {"acceptance": validation["acceptance"], "failed_gates": validation["failed_gates"],
            "offset_ns": frozen[0]["offset_ns"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("record", "estimate", "freeze", "qualify", "audit-b04"))
    parser.add_argument("--workset", type=Path, required=True, help="immutable accepted Phase 3A workset")
    parser.add_argument("--confirmed", type=Path, required=True, help="sealed B04 stationary/screening directories")
    parser.add_argument("--suite", type=Path, required=True, help="fresh qualification output root")
    parser.add_argument("--role", choices=ROLES)
    parser.add_argument("--imu-library", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    try:
        if any(args.suite.resolve().is_relative_to(path.resolve()) for path in (args.workset, args.confirmed)):
            raise ValueError("Use an output root outside the sealed source worksets")
        names = {"calibration": "calibration-retry-20261215T145325Z", "fit": "fit-retry-20261215T145325Z",
                 "evaluation": "evaluation-retry-20261215T150929Z", "reference": "offline-retry-20261215T150929Z"}
        phase_a = day3b.load_evidence(args.workset, names)
        if phase_a.manifests["fit"] != FIT_MANIFEST:
            raise ValueError("Use the immutable accepted Phase 3A fit")
        provenance = native_screening.verified_inputs(args.confirmed, phase_a.fit)
        ctx = Context(phase_a.fit, provenance | {"phase3a_fit_manifest_sha256": FIT_MANIFEST,
                                                "camera_signature": phase_a.fit["camera_signature"],
                                                "protocol": PROTOCOL}, args.suite)
        inputs = {"qualification_context": ctx.inputs}
        if args.action == "audit-b04":
            if args.archive is None:
                raise ValueError("--archive is required for B04 archive reconciliation")
            result = native_screening.audit(args.archive, args.confirmed, ctx.reference)
            args.suite.mkdir(parents=True, exist_ok=False)
            write_json(args.suite / "b04-confirmed-audit.json", result)
            print("PASS sealed B04 stationary and screening audit")
            return 0
        if args.action == "record":
            model = day3.require_pi()
            role = args.role
            if role is None or args.imu_library is None:
                raise ValueError("Recording requires --role and --imu-library")
            if day3.digest(args.imu_library) != provenance["native_imu_sha256"]:
                raise ValueError("Use the native IMU shared library from the accepted stationary screening")
            ffmpeg = which("ffmpeg")
            if not ffmpeg or os.environ.get("EVS_I420_BACKEND") != "libyuv":
                raise day3.Blocked("Use the installed Pi FFmpeg and export EVS_I420_BACKEND=libyuv")
            encoder = {"name": "h264_v4l2m2m", "i420": "libyuv", "ffmpeg_sha256": day3.digest(Path(ffmpeg))}
            inputs |= {"device_model": model, "raw_encoder": encoder, "operator_ready": True}
            identity = capture_identity({"git": day3.profile_git_state(), "inputs": inputs})
            predecessor = None
            if role == "estimate-b":
                previous, predecessor, _, _ = checked_analysis(ctx, "estimate-a")
                if previous["capture_identity"] != identity:
                    raise ValueError("Estimate B requires the same capture revision and encoder as estimate A")
            if role == "holdout":
                candidate, predecessor = require_frozen(ctx)
                if candidate["capture_identity"] != identity:
                    raise ValueError("Held-out recording requires the frozen candidate's capture workload")
            day3.require_ready(f"Native timing qualification {role}. Confirm Technical Lead approval for this stage.",
                               "About 2 seconds for bias and 20 seconds of capture.",
                               "Keep still for 4 seconds, roll with variable cadence for 12 seconds, then keep still for 4 seconds. Follow the cues.")
            status = day3.run_experiment(
                ctx.suite / role, f"native-time-{role}",
                lambda target: record(ctx, target, args.imu_library, role, predecessor),
                inputs=inputs | {"predecessor_manifest_sha256": predecessor},
            )
        elif args.action == "estimate":
            if args.role not in ROLES[:2]:
                raise ValueError("Independent estimation requires --role estimate-a or estimate-b")
            status = day3.run_experiment(ctx.suite / f"{args.role}-fit", "native-time-estimate",
                                         lambda target: analyze(ctx, target, args.role), inputs=inputs)
        elif args.action == "freeze":
            def freeze(target: Path) -> dict:
                candidate = build_candidate(ctx)
                write_json(target / "candidate.json", candidate)
                return candidate

            status = day3.run_experiment(ctx.suite / "frozen", "native-time-freeze", freeze, inputs=inputs)
        else:
            status = day3.run_experiment(ctx.suite / "qualification", "native-time-qualify",
                                         lambda target: qualify(ctx, target), inputs=inputs)
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
