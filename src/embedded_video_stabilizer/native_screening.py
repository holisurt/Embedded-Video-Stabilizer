"""Read-only audit and provenance gate for the accepted native stationary runs."""

from hashlib import file_digest
from itertools import pairwise
from math import isclose
from pathlib import Path
import tarfile

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.imu.live_capture import validate_stationary_window
from embedded_video_stabilizer.imu.mpu6050 import ImuObservation
from embedded_video_stabilizer.live import summarize_imu_csv
from embedded_video_stabilizer.live_roll import DURATION_COLUMNS, FIT_MANIFEST, gates, phase_latency
from embedded_video_stabilizer.recording import read_json, rows
from embedded_video_stabilizer.telemetry import percentiles_ns

REVISION = "ee0c30ad86154e5de92a3c13aca8f05988728905"
ARCHIVE_SHA256 = "ec9091cc78219f6fcba9e10a5733003b32f39335b5a9d5e9bd02238ec5580269"
CONFIRMED = {
    "stationary-confirmation": ("live-native-stationary", "81fc4896407b0f908ddc3e3775e1f985f3e070320676e22e04b032204d96358f", 240),
    "screening": ("live-screening", "22e2da905fd783e2a1e8bef3f2dcd54a5389617efde6d5c7ae501c0e89f1aa85", 1800),
}


def verified_inputs(path: Path, reference: dict) -> dict:
    """Match exact accepted seals, plus the calibration and camera chain."""
    records = {}
    for name, (command, expected, _) in CONFIRMED.items():
        if day3.checked_evidence(path / name, command) != expected:
            raise ValueError(f"Unexpected accepted stationary manifest for {name}")
        record = read_json(path / name / "experiment.json")
        inputs = record["inputs"]
        if (record["git"]["revision"] != REVISION or inputs["fit_manifest_sha256"] != FIT_MANIFEST
                or inputs["camera_signature"] != reference["camera_signature"]
                or inputs["axis_in_imu"] != reference["axis_in_imu"]
                or inputs["offset_ns"] != reference["offset_ns"] or inputs["clock"] != "CLOCK_BOOTTIME"
                or inputs["imu_backend"] != "native" or inputs["gpu_dispatch"] != "worker"):
            raise ValueError(f"Incompatible native screening provenance for {name}")
        records[name] = inputs
    stationary, screen = records.values()
    if (screen["prior_manifest_sha256"] != CONFIRMED["stationary-confirmation"][1]
            or not screen["screening"] or stationary["screening"]
            or any(stationary[k] != screen[k] for k in ("imu_library_sha256", "library_sha256", "input_manifests"))):
        raise ValueError("Native stationary and screening proof do not form a matched chain")
    return {
        "stationary_manifest_sha256": CONFIRMED["stationary-confirmation"][1],
        "screening_manifest_sha256": CONFIRMED["screening"][1],
        "screening_source_revision": REVISION,
        "native_imu_sha256": screen["imu_library_sha256"],
        "screening_gpu_sha256": screen["library_sha256"],
    }


def verify_archive(archive: Path, root: Path) -> None:
    expected = {f"{name}/{p.name}": p for name in CONFIRMED for p in (root / name).iterdir() if p.is_file()}
    seen = set()
    with tarfile.open(archive, "r:*") as source:
        for member in source:
            if member.isdir():
                continue
            if not member.isfile() or member.name not in expected or member.name in seen:
                raise ValueError("Unexpected member of B04 confirmation archive")
            with source.extractfile(member) as content:
                if file_digest(content, "sha256").hexdigest() != day3.digest(expected[member.name]):
                    raise ValueError(f"Archive payload changed: {member.name}")
            seen.add(member.name)
    if seen != expected.keys():
        raise ValueError("Incomplete B04 confirmation archive")


def check_bias(imu: list[dict], bias: dict, first_frame_ns: int) -> None:
    """Reconstruct the fresh stationary window using the original register counts."""
    first, last = bias["first_sample_id"], bias["last_sample_id"]
    if not 0 <= first < last < len(imu) or last-first != 199:
        raise ValueError("Expected a complete 200-sample startup bias window")
    window = []
    for index in range(first, last+1):
        row = imu[index]
        if int(row["sample_id"]) != index or row["status"] != "queued":
            raise ValueError("Startup bias contains an invalid observation")
        window.append(ImuObservation(
            index, int(row["ready_ns"]), int(row["read_start_ns"]), int(row["read_complete_ns"]),
            tuple(int(row[f"{k}_raw"]) for k in ("ax", "ay", "az", "temperature", "gx", "gy", "gz")),
        ))
    calculated = validate_stationary_window(window, "native qualification evidence")
    if window[-1].read_complete_ns >= first_frame_ns or any(
        not isclose(a, b, rel_tol=0, abs_tol=1e-12)
        for a, b in zip(calculated["gyro_bias_rad_s"], bias["gyro_bias_rad_s"], strict=True)
    ):
        raise ValueError("Fresh startup bias does not match raw observations before frame 0")


def audit_run(path: Path, count: int, reference: dict) -> dict:
    meas = read_json(path / "metrics.json")
    camera = list(rows(path / "camera.csv"))
    accounting = list(rows(path / "accounting.csv"))
    decisions = list(rows(path / "decisions.csv"))
    imu = list(rows(path / "imu.csv"))
    thermal = list(rows(path / "thermal.csv"))
    ids = list(range(count))
    cam_sensor = [int(row["sensor_ns"]) for row in camera]
    cam_observed = [int(row["observed_ns"]) for row in camera]
    seqs = [int(row["sequence"]) for row in camera]
    if (any([int(row["frame_id"]) for row in data] != ids for data in (camera, accounting, decisions))
            or any(row["status"] != "queued" or row["scaler_crop"] != reference["camera_signature"]["scaler_crop"]
                   or int(row["exposure_us"]) <= 0 for row in camera)
            or any(row["status"] != "stabilized" for row in accounting + decisions)
            or [int(row["sensor_ns"]) for row in accounting] != cam_sensor
            or any(not 0 < b-a <= roll.FRAME_GAP_NS for a, b in pairwise(cam_sensor))
            or any(b-a != 1 for a, b in pairwise(seqs))):
        raise ValueError(f"Frame lineage, signature or status mismatch in {path.name}")
    configuration = read_json(path / "camera-configuration.json")
    signature = roll.stream_signature(configuration["rotation_deg"], configuration, camera[0]["scaler_crop"])
    if signature != reference["camera_signature"] or configuration["active_transform"] != {"hflip": 0, "vflip": 0, "transpose": 0}:
        raise ValueError("Negotiated camera configuration mismatch")
    done = [int(row["gpu_done_ns"]) for row in decisions]
    if (any(not a < b for a, b in pairwise(done))
            or any(int(row["sensor_to_gpu_done_ns"]) != t-s or int(row["callback_to_gpu_done_ns"]) != t-o
                   or not s <= o <= int(row["gpu_start_ns"]) <= t
                   or int(row["callback_to_gpu_start_ns"]) != int(row["gpu_start_ns"])-o
                   for row, t, s, o in zip(decisions, done, cam_sensor, cam_observed))):
        raise ValueError("GPU timing reconciliation failed")
    phase = phase_latency(decisions, cam_observed[-1])
    steady = [t for t, row in zip(done, decisions) if row["phase"] == "stream"]
    if (phase != meas["timing_by_phase"] or [row["phase"] for row in decisions] != ["stream"]*(count-15)+["tail"]*15
            or {k: percentiles_ns(int(r[k]) for r in decisions) for k in DURATION_COLUMNS} != meas["timing"]
            or (len(steady)-1)*1e9/(steady[-1]-steady[0]) != meas["steady_processing_fps"]):
        raise ValueError("Reported GPU metrics disagree with frame ledger")
    win = [cam_observed[0], cam_observed[-1]]
    metrics = summarize_imu_csv(path / "imu.csv", *win)
    stamps = [int(row["ready_ns"]) for row in imu]
    if (win != meas["imu_observation_window_ns"] or win != meas["accounting"]["observation_window_ns"]
            or any(metrics[k] != meas["imu"][k] for k in metrics if k != "interval_std_ms")
            or not isclose(metrics["interval_std_ms"], meas["imu"]["interval_std_ms"], abs_tol=1e-12)
            or any(not a < b for a, b in pairwise(stamps))
            or any(int(row["sample_id"]) != i or row["status"] != "queued"
                   or not stamps[i] <= int(row["read_start_ns"]) <= int(row["read_complete_ns"])
                   for i, row in enumerate(imu))):
        raise ValueError("IMU intervals or observation ledger mismatch")
    check_bias(imu, read_json(path / "bias.json"), cam_sensor[0])
    dispatch = list(rows(path / "imu-dispatch.csv"))
    lo, hi = meas["pose_stream"]["imu_source_id_range"]
    if ([int(row["sample_id"]) for row in dispatch] != list(range(lo, hi+1))
            or len(dispatch) != meas["pose_stream"]["imu_received"]
            or any(int(row["ready_ns"]) != stamps[i]
                   or int(row["read_complete_ns"]) != int(imu[i]["read_complete_ns"])
                   or int(row["consumer_dequeued_ns"]) < int(row["read_complete_ns"])
                   for i, row in zip(range(lo, hi+1), dispatch))):
        raise ValueError("Consumer IMU lineage mismatch")
    received_gaps = sum(b-a >= IMU_GAP_NS for a, b in pairwise(stamps[lo:hi+1]))
    if (received_gaps != meas["pose_stream"]["imu_intervals_at_or_above_10ms"]
            or meas["native_imu_fifo"]["overflow"] or meas["gpu_work_queue"]["overflow"]
            or max(float(row["temperature_c"]) for row in thermal) != meas["health"]["sampled_peak_c"]
            or any(int(row["throttled"]) or int(row["new_flags"]) or row["error"] for row in thermal)
            or max(float(row["invalid_fraction"]) for row in decisions) != meas["max_invalid_fraction"]
            or meas["gpu_completed_frames"] != count or meas["acceptance"] != "PASS" or gates(meas)):
        raise ValueError("Stationary acceptance or thermal evidence mismatch")
    return {
        "frames": count, "steady_fps": meas["steady_processing_fps"], "imu": metrics,
        "whole_csv_gaps": sum(b-a >= IMU_GAP_NS for a, b in pairwise(stamps)),
        "received_imu_gaps": received_gaps, "health": meas["health"],
        "stream_sensor_to_gpu_median_ms": phase["stream"]["timing"]["sensor_to_gpu_done_ns"]["median_ms"],
        "aggregate_warp_median_ms": meas["timing"]["warp_call_ns"]["median_ms"],
        "stream_warp_median_ms": phase["stream"]["timing"]["warp_call_ns"]["median_ms"],
    }


def audit(archive: Path, root: Path, reference: dict) -> dict:
    if day3.digest(archive) != ARCHIVE_SHA256:
        raise ValueError("B04 confirmation archive does not match the operator's published SHA-256")
    verify_archive(archive, root)
    provenance = verified_inputs(root, reference)
    return {"archive_sha256": ARCHIVE_SHA256, "provenance": provenance,
            "runs": {name: audit_run(root / name, count, reference) for name, (_, _, count) in CONFIRMED.items()}}
