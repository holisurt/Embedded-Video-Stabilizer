"""Experimental streaming roll replay for sealed Phase 3A recordings."""

import argparse
from contextlib import ExitStack
import csv
from dataclasses import dataclass
from heapq import merge
import json
from pathlib import Path
import platform
from time import perf_counter_ns, sleep

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.gpu.validation import GATES, validate_geometry
from embedded_video_stabilizer.recording import (
    decode_video, frame_pts_ns, profile_git_state, read_json, rows, software_writer, staged_directory, write_json,
)
from embedded_video_stabilizer.roll_stream import RollDecision, RollFrame, RollStream
from embedded_video_stabilizer.stab.warp import CenteredRollWarp, WarpRequest, warp_cpu
from embedded_video_stabilizer.telemetry import WorkloadClock, percentiles_ns

REFERENCE_REVISION = "32e461dadf80f04113a6762410953aae4955c584"
POSE_TOL = 1e-12
MATRIX_TOL = 1e-9
QUALITY_TOL = {"rotation_deg_per_frame": 0.002, "feature_px": 0.03, "reduction_fraction": 0.005}


@dataclass(frozen=True)
class ReplayEvidence:
    take: roll.Take
    fit: dict
    reference: dict
    reference_frames: Path
    manifests: dict[str, str]


def linked_run(workset: Path, command: str, manifest_hash: str) -> Path:
    for path in workset.iterdir():
        manifest = path / "SHA256SUMS"
        if manifest.is_file() and day3.digest(manifest) == manifest_hash:
            day3.checked_evidence(path, command)
            return path
    raise day3.Blocked(f"Missing sealed {command} run referenced by capture provenance")


def load_evidence(workset: Path, names: dict[str, str]) -> ReplayEvidence:
    commands = {"calibration": "calibration", "fit": "fit", "evaluation": "evaluation", "reference": "evaluate"}
    if any(Path(name).name != name or name in ("", ".", "..") for name in names.values()):
        raise ValueError("Run arguments must be directory names within the workset")
    paths = {kind: workset/name for kind, name in names.items()}
    hashes = {kind: day3.checked_evidence(paths[kind], command) for kind, command in commands.items()}
    calibration = roll.read_take(paths["calibration"], "calibration")
    take = roll.read_take(paths["evaluation"], "evaluation")
    fit = read_json(paths["fit"] / "fit.json")
    reference = read_json(paths["reference"] / "result/metrics.json")
    provenance = read_json(paths["reference"] / "provenance.json")
    orientation_hash = fit["day3"]["orientation_manifest_sha256"]
    confirmed = linked_run(workset, "confirm-orientation", orientation_hash)
    confirmation = read_json(confirmed / "orientation-confirmed.json")
    snapshot_hash = confirmation["snapshot_manifest_sha256"]
    snapshot = linked_run(workset, "orientation", snapshot_hash)
    camera_signature = roll.camera_signature(take)
    day3.compatible_fit(fit, camera_signature, orientation_hash)
    if (fit["day3"]["calibration_capture_manifest_sha256"] != hashes["calibration"]
            or fit["source_session"] != calibration.metadata["session"]
            or fit["source_session"] == take.metadata["session"]
            or take.metadata["day3"]["fit_manifest_sha256"] != hashes["fit"]
            or take.metadata["day3"]["offset_ns"] != fit["offset_ns"]
            or fit["day3"]["stationary_bias"] != calibration.metadata["bias"]
            or camera_signature != roll.camera_signature(calibration)
            or confirmation["camera_signature"] != camera_signature
            or read_json(snapshot / "orientation.json")["camera_signature"] != camera_signature
            or confirmation["visual_confirmation"] != "PASS"
            or confirmation["snapshot_sha256"] != day3.digest(snapshot / "orientation.png")
            or reference["acceptance"] != "PASS" or reference["provisional_calibration"] != fit
            or reference["evaluation_session"] != take.metadata["session"]
            or provenance["evaluation_capture_manifest_sha256"] != hashes["evaluation"]
            or provenance["fit_manifest_sha256"] != hashes["fit"]
            or (reference["lookahead_frames"], reference["smoothing_strength"], reference["crop_zoom_both"])
            != (roll.LOOKAHEAD_FRAMES, roll.SMOOTHING_STRENGTH, roll.CROP_ZOOM)):
        raise ValueError("Phase 3A capture, fit, orientation or offline reference provenance disagrees")
    hashes.update(orientation=orientation_hash, snapshot=snapshot_hash)
    for kind, item in (("calibration", calibration), ("evaluation", take)):
        metadata = item.metadata["day3"]
        if (metadata["protocol"] != day3.PROTOCOL or metadata["orientation_manifest_sha256"] != orientation_hash
                or metadata["git"]["revision"] != REFERENCE_REVISION):
            raise ValueError(f"Unexpected Phase 3A capture provenance for {kind}")
        hashes[f"{kind}_stationary"] = metadata["stationary_manifest_sha256"]
        linked_run(workset, "stationary", hashes[f"{kind}_stationary"])
    if fit["day3"]["capture_git"] != calibration.metadata["day3"]["git"]:
        raise ValueError("The sealed fit references a different calibration source revision")
    return ReplayEvidence(take, fit, reference, paths["reference"] / "result/frames.csv", hashes)


def camera_events(take: roll.Take, decode_ns: list[int]):
    frames = iter(decode_video(take.path / "raw.mp4", roll.FPS, roll.SIZE))
    last = -1
    for row in rows(take.path / "frames.csv"):
        start = perf_counter_ns()
        pixels = next(frames, None)
        decode_ns.append(perf_counter_ns()-start)
        observed_ns = int(row["observed_ns"])
        if pixels is None or observed_ns <= last:
            raise ValueError("Replay camera decode or callback order failed")
        last = observed_ns
        yield observed_ns, RollFrame(int(row["frame_id"]), int(row["sensor_ns"]), observed_ns, pixels)
    if next(frames, None) is not None:
        raise ValueError("Replay video has extra frames")


def imu_events(take: roll.Take, gap_log):
    last = -1
    for index, row in enumerate(rows(take.path / "imu.csv")):
        complete = int(row["read_complete_ns"])
        if complete <= last:
            raise ValueError("Replay IMU read completion order failed")
        last = complete
        if index and take.imu_times[index]-take.imu_times[index-1] >= roll.IMU_GAP_NS:
            gap_log.writerow((index-1, index, take.imu_times[index-1], take.imu_times[index],
                              take.imu_times[index]-take.imu_times[index-1]))
        yield complete, (index, take.imu_times[index], take.rates[index], row["status"] == "queued")


def measure_visual_quality(target: Path, accepted: dict) -> dict:
    motion = [np.asarray(list(roll.motion_stream(decode_video(target/name, roll.FPS, roll.SIZE))))
              for name in ("raw_same_crop.mp4", "stabilized.mp4")]
    if any(len(signal) != accepted["decoded_pairs_and_comparison"] for signal in motion):
        raise ValueError("Decoded streaming video count differs from accepted Phase 3A count")
    common = np.isfinite(motion[0][:, 0]) & np.isfinite(motion[1][:, 0])
    if not common.any():
        return {"common_pairs": 0, "pass": False}
    rms = np.sqrt(np.mean(np.stack(motion)[:, common, :]**2, axis=1))
    rotation = np.rad2deg(rms[:, 0])
    gain = float(1-rotation[1]/rotation[0]) if rotation[0] > 0 else 0.0
    delta = {
        "rotation_deg_per_frame": float(np.max(np.abs(rotation-accepted["image_rotation_rms_deg_per_frame_raw_stabilized"]))),
        "feature_px": float(np.max(np.abs(rms[:, 1]-accepted["feature_displacement_rms_px_raw_stabilized"]))),
        "reduction_fraction": abs(gain-accepted["rotation_reduction_fraction"]),
    }
    return {
        "common_pairs": int(common.sum()), "rotation_rms_deg_per_frame_raw_stabilized": rotation.tolist(),
        "feature_displacement_rms_px_raw_stabilized": rms[:, 1].tolist(), "rotation_reduction_fraction": gain,
        "phase3a_absolute_deltas": delta, "cross_host_tolerances": QUALITY_TOL,
        "pass": bool(common.sum() >= 0.75*(len(common)-1) and rotation[0] >= 0.08 and gain >= 0.15
                     and all(delta[key] <= limit for key, limit in QUALITY_TOL.items())),
    }


def pixel_parity(cpu: np.ndarray, cpu_mask: np.ndarray, gpu: np.ndarray) -> tuple[float, float, int, float, bool]:
    gpu_mask = gpu[..., 3] == 255
    common = cpu_mask & gpu_mask
    if not common.any():
        raise ValueError("CPU/GPU warp has no common valid pixels")
    residual = np.abs(gpu[..., :3].astype(np.int16)-cpu.astype(np.int16))[common]
    return (float(residual.mean()), float(np.percentile(residual, 99)), int(residual.max()),
            float((gpu_mask == cpu_mask).mean()), not bool(gpu[..., :3][~gpu_mask].any()))


def replay(evidence: ReplayEvidence, target: Path, mode: str, library: Path | None, *, require_v3d: bool) -> dict:
    take, fit = evidence.take, evidence.fit
    geometry = CenteredRollWarp(roll.SIZE, roll.CROP_ZOOM)
    crop = WarpRequest(roll.SIZE, geometry.zoom)
    left, right, a, b = roll.covered_section(take, 0, fit["offset_ns"])
    reference = roll.stabilized_poses(take, fit, left, right, a, b) if mode == "cpu" else None
    accepted_rows = iter(rows(evidence.reference_frames))
    stages = {name: [] for name in ("decode_ns", "decision_ns", "bgrx_ns", "warp_call_ns", "upload_submit_ns",
                                     "draw_submit_ns", "readback_ns", "arrival_lateness_ns")}
    max_measured_delta = max_smoothed_delta = max_matrix_delta = invalid_max = 0.0
    parity_max = [0., 0., 0, 1., True]
    emitted = 0
    lineage = True
    finishing = False
    steady_count = steady_first = steady_last = 0
    renderer = graphics = None
    first_event = None
    with ExitStack() as stack:
        ledger = csv.writer(stack.enter_context((target / "frames.csv").open("x", newline="")))
        ledger.writerow(("source_frame_id", "sensor_ns", "observed_ns", "status", "reason", "output_index",
                         "output_pts_ns", "invalid_fraction", "warp_call_ns", "upload_submit_ns", "draw_submit_ns",
                         "readback_ns", "submission_phase"))
        gap_log = csv.writer(stack.enter_context((target / "imu-gaps.csv").open("x", newline="")))
        gap_log.writerow(("left_sample_id", "right_sample_id", "left_ready_ns", "right_ready_ns", "interval_ns"))
        if mode == "cpu":
            raw = stack.enter_context(software_writer(target / "raw_same_crop.mp4", roll.FPS, roll.SIZE))
            stabilized = stack.enter_context(software_writer(target / "stabilized.mp4", roll.FPS, roll.SIZE))
        else:
            if library is None:
                raise ValueError("GPU replay requires an explicit native library")
            gpu = stack.enter_context(NativeWarp(library, roll.SIZE, require_v3d=require_v3d))
            renderer, graphics = gpu.renderer, gpu.graphics_info

        def consume(decision: RollDecision) -> None:
            nonlocal emitted, lineage, max_measured_delta, max_smoothed_delta, max_matrix_delta, invalid_max
            nonlocal steady_count, steady_first, steady_last, parity_max
            start = perf_counter_ns()
            frame = decision.frame
            row = (frame.frame_id, frame.sensor_ns, frame.observed_ns, decision.status, decision.reason)
            if decision.status != "stabilized":
                ledger.writerow(row + ("",)*7)
                return
            request, pose = decision.request, decision.pose
            assert request is not None and pose is not None
            pts = frame_pts_ns(emitted, roll.FPS)
            expected = next(accepted_rows, None)
            lineage &= expected is not None and (frame.frame_id, frame.sensor_ns, pts) == (
                int(expected["source_frame_id"]), int(expected["sensor_ns"]), int(expected["output_pts_ns"]),
            )
            timing = ("", "", "")
            if mode == "cpu":
                before, _ = warp_cpu(frame.pixels, crop)
                warp_start = perf_counter_ns()
                after, mask = warp_cpu(frame.pixels, request)
                warp_call = perf_counter_ns()-warp_start
                raw.write(before)
                stabilized.write(after)
                if left <= frame.frame_id < right:
                    expected_pose = reference[frame.frame_id-left]
                    expected_request = geometry.request(expected_pose.measured, expected_pose.smoothed)
                    max_measured_delta = max(max_measured_delta, quaternion_delta(pose.measured, expected_pose.measured))
                    max_smoothed_delta = max(max_smoothed_delta, quaternion_delta(pose.smoothed, expected_pose.smoothed))
                    max_matrix_delta = max(max_matrix_delta, float(np.max(np.abs(
                        request.source_to_output-expected_request.source_to_output,
                    ))))
            else:
                converted_at = perf_counter_ns()
                bgrx = cv2.cvtColor(frame.pixels, cv2.COLOR_BGR2BGRA)
                warp_start = perf_counter_ns()
                stages["bgrx_ns"].append(warp_start-converted_at)
                processed, native = gpu.process(bgrx, request, frame_id=frame.frame_id)
                warp_call = perf_counter_ns()-warp_start
                if native.frame_id != frame.frame_id:
                    raise RuntimeError("Native processing returned a different source frame ID")
                mask = processed[..., 3] == 255
                timing = (native.upload_submit_ns, native.draw_submit_ns, native.readback_ns)
                for key, duration in zip(("upload_submit_ns", "draw_submit_ns", "readback_ns"), timing):
                    stages[key].append(duration)
                if mode == "gpu-parity":
                    cpu, cpu_mask = warp_cpu(frame.pixels, request)
                    mae, p99, largest, agreement, black = pixel_parity(cpu, cpu_mask, processed)
                    parity_max = [max(parity_max[0], mae), max(parity_max[1], p99), max(parity_max[2], largest),
                                  min(parity_max[3], agreement), parity_max[4] and black]
            end = perf_counter_ns()
            if not finishing:
                if not steady_count:
                    steady_first = end
                steady_last = end
                steady_count += 1
            invalid_fraction = float((~mask).mean())
            invalid_max = max(invalid_max, invalid_fraction)
            ledger.writerow(row + (emitted, pts, invalid_fraction, warp_call, *timing,
                                   "tail_drain" if finishing else "stream"))
            stages["warp_call_ns"].append(warp_call)
            stages["decision_ns"].append(end-start)
            emitted += 1

        stream = RollStream(roll.SIZE, fit["axis_in_imu"], take.bias, fit["offset_ns"], consume,
                            lookahead=roll.LOOKAHEAD_FRAMES, strength=roll.SMOOTHING_STRENGTH, zoom=roll.CROP_ZOOM)
        clock = WorkloadClock()
        events = merge(imu_events(take, gap_log), camera_events(take, stages["decode_ns"]), key=lambda event: event[0])
        for event_ns, observation in events:
            if first_event is None:
                first_event, replay_start = event_ns, perf_counter_ns()
            if mode == "gpu-paced":
                deadline = replay_start + event_ns-first_event
                remaining = deadline-perf_counter_ns()
                if remaining > 0:
                    sleep(remaining/1e9)
                stages["arrival_lateness_ns"].append(max(0, perf_counter_ns()-deadline))
            if isinstance(observation, RollFrame):
                stream.push_frame(observation)
            else:
                sample_id, ready_ns, rate, valid = observation
                stream.push_imu(sample_id, ready_ns, rate, valid=valid)
        finishing = True
        stream.finish()
        timing_summary = clock.summary()

    counts = stream.summary()
    complete = sum(counts["frame_outcomes"].values()) == counts["frames_received"] == len(take.frame_times)
    lineage &= next(accepted_rows, None) is None and emitted == right-left
    steady_fps = (steady_count-1)*1e9/(steady_last-steady_first) if steady_last > steady_first else None
    pass_gate = bool(complete and lineage and counts["frame_outcomes"]["dropped"] == 0 and invalid_max <= 0.05)
    result = {
        "mode": mode, "renderer": renderer, "graphics": graphics, "platform": platform.machine(),
        "accounting": counts, "complete_accounting": complete,
        "source_lineage_exact": lineage, "accepted_source_frame_range": [left, right-1], "max_invalid_fraction": invalid_max,
        "max_interval_in_phase3a_supported_section_ns": max(np.diff(take.imu_times[a:b]).tolist()),
        "camera_fps_from_recorded_sensor_times": evidence.reference["camera_frame_rate_from_timestamps"],
        "timing": timing_summary | {
            "throughput_fps_including_imu_lead_tail_and_dispatch": emitted/timing_summary["wall_s"],
            "steady_output_fps_excluding_eof_drain": steady_fps,
            "warp_calls_per_sum_of_synchronous_warp_call_seconds": emitted*1e9/max(1, sum(stages["warp_call_ns"])),
            "stages": {name: percentiles_ns(values) for name, values in stages.items()},
        },
    }
    if mode == "gpu-paced":
        result["paced_fps_gate"] = {"minimum": 29.7, "pass": steady_fps is not None and steady_fps >= 29.7}
        pass_gate &= result["paced_fps_gate"]["pass"]
    if mode == "cpu":
        result["pose_warp_parity"] = {
            "measured_quaternion_l2_max": max_measured_delta, "smoothed_quaternion_l2_max": max_smoothed_delta,
            "source_to_output_matrix_max_abs_delta": max_matrix_delta,
            "quaternion_l2_tolerance": POSE_TOL, "matrix_abs_tolerance": MATRIX_TOL,
        }
        result["visual_quality"] = measure_visual_quality(target, evidence.reference)
        pass_gate &= (max(max_measured_delta, max_smoothed_delta) <= POSE_TOL and max_matrix_delta <= MATRIX_TOL
                      and result["visual_quality"]["pass"])
    if mode == "gpu-parity":
        geometry_result = validate_geometry(library, roll.SIZE, target / "geometry", require_v3d=require_v3d)
        result["cpu_gpu_parity"] = dict(zip(("max_frame_mae", "max_frame_p99", "max_channel_error",
                                            "min_frame_mask_agreement", "invalid_pixels_black"), parity_max))
        result["cpu_gpu_parity"]["synthetic_geometry_acceptance"] = geometry_result["acceptance"]
        pass_gate &= (parity_max[0] <= GATES["valid_mae_max"] and parity_max[1] <= GATES["valid_p99_max"]
                      and parity_max[2] <= GATES["valid_max"] and parity_max[3] >= GATES["mask_agreement_min"]
                      and parity_max[4] and geometry_result["acceptance"] == "PASS")
    result["acceptance"] = "PASS" if pass_gate else "FAIL"
    return result


def quaternion_delta(a: np.ndarray, b: np.ndarray) -> float:
    return float(min(np.linalg.norm(a-b), np.linalg.norm(a+b)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("cpu", "gpu-parity", "gpu-unpaced", "gpu-paced"))
    parser.add_argument("workset", type=Path)
    parser.add_argument("output", type=Path)
    for name in ("calibration", "fit", "evaluation", "reference"):
        parser.add_argument(f"--{name}", required=True, metavar="RUN_DIRECTORY_NAME")
    parser.add_argument("--library", type=Path)
    parser.add_argument("--allow-host-renderer", action="store_true", help="permit non-V3D EGL on a non-Pi host")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    try:
        if args.output.resolve().is_relative_to(args.workset.resolve()):
            raise ValueError("Replay output must be outside the original evidence workset")
        if args.mode != "cpu" and (args.library is None or not args.library.is_file()):
            raise day3.Blocked("Supply the built native warp with --library")
        if args.allow_host_renderer and platform.machine() == "aarch64":
            raise ValueError("Native replay on ARM64 requires V3D")
        names = {name: getattr(args, name) for name in ("calibration", "fit", "evaluation", "reference")}
        evidence = load_evidence(args.workset, names)
        with staged_directory(args.output) as stage:
            write_json(stage / "experiment.json", {
                "experiment_id": "D3B-B02" if args.mode == "cpu" else "D3B-B03",
                "label": "EXPERIMENTAL STREAMING ROLL REPLAY", "mode": args.mode,
                "analysis_git": profile_git_state(), "input_revision": REFERENCE_REVISION,
                "input_manifest_sha256": evidence.manifests, "camera_signature": evidence.fit["camera_signature"],
                "offset_ns": evidence.fit["offset_ns"], "axis_in_imu": evidence.fit["axis_in_imu"],
                "bias_rad_s": evidence.take.bias.tolist(), "fps": roll.FPS,
                "lookahead": roll.LOOKAHEAD_FRAMES, "strength": roll.SMOOTHING_STRENGTH, "zoom": roll.CROP_ZOOM,
                "library_sha256": day3.digest(args.library) if args.library else None,
                "version": {"python": platform.python_version(), "opencv": cv2.__version__, "numpy": np.__version__},
            })
            result = replay(evidence, stage, args.mode, args.library, require_v3d=not args.allow_host_renderer)
            write_json(stage / "metrics.json", result)
            (stage / "SHA256SUMS").write_text(day3.evidence_manifest(stage), encoding="utf-8")
    except (day3.Blocked, FileNotFoundError, FileExistsError, PermissionError) as error:
        print(f"BLOCKED {error}", flush=True)
        return 2
    except KeyboardInterrupt:
        print("FAIL Replay interrupted", flush=True)
        return 1
    except (OSError, ValueError, TypeError, RuntimeError, KeyError, cv2.error) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1
    print(f"{result['acceptance']} {args.mode} {args.output}", flush=True)
    print(json.dumps(result, indent=2, allow_nan=False), flush=True)
    return 0 if result["acceptance"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
