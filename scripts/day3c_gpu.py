"""C04 offline CPU/GLES warp parity using sealed synthetic C03 replays."""

import argparse
from dataclasses import dataclass
from itertools import zip_longest
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from embedded_video_stabilizer import c03, c03_fixture, day3
from embedded_video_stabilizer.calibration import load_calibration
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.gpu.validation import GATES as DAY2_GATES
from embedded_video_stabilizer.recording import (
    decode_video, frame_pts_ns, profile_git_state, read_json, rows, staged_directory, write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, rotation_warp, warp_cpu
from scripts import day3c_cpu

GATES = {
    "mae": DAY2_GATES["valid_mae_max"], "p95": 3, "p99": DAY2_GATES["valid_p99_max"],
    "maximum": DAY2_GATES["valid_max"], "mask_mismatch_fraction": 0.0001,
    "landmark_max_px": DAY2_GATES["marker_error_px_max"],
}
CPU_FILES = (
    "scripts/day3c_cpu.py", "src/embedded_video_stabilizer/c03.py", "src/embedded_video_stabilizer/c03_fixture.py",
    "src/embedded_video_stabilizer/stab/orientation.py", "src/embedded_video_stabilizer/stab/smoothing.py",
    "src/embedded_video_stabilizer/stab/warp.py", "src/embedded_video_stabilizer/recording.py",
)


@dataclass(frozen=True)
class Pair:
    cpu: np.ndarray
    gpu: np.ndarray
    cpu_mask: np.ndarray
    gpu_mask: np.ndarray
    invalid_black: bool
    geometric_difference: int


def gpu_warp(backend: NativeWarp, image: np.ndarray, request: WarpRequest, frame_id: int) -> tuple[np.ndarray, np.ndarray]:
    upload = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    rgba, lineage = backend.process(upload, request, frame_id=frame_id)
    if lineage.frame_id != frame_id or np.any((rgba[..., 3] != 0) & (rgba[..., 3] != 255)):
        raise ValueError("Native warp returned invalid lineage or nonbinary alpha")
    return rgba[..., :3].copy(), rgba[..., 3] == 255


def warp_pair(backend: NativeWarp, rectifier: c03.Rectifier, rectified: np.ndarray,
              request: WarpRequest, frame_id: int) -> Pair:
    cpu, cpu_mask = rectifier.warp(rectified, request)
    _, cpu_geometry = warp_cpu(rectified, request)
    gpu, gpu_geometry = gpu_warp(backend, rectified, request, frame_id)
    gpu_black = not np.any(gpu[~gpu_geometry])
    if rectifier.support is not None:
        support = cv2.warpPerspective(rectifier.support, request.output_to_source, request.image_size_px,
                                      flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                      borderMode=cv2.BORDER_CONSTANT) >= 1.0
        if not np.array_equal(cpu_mask, cpu_geometry & support):
            raise ValueError("C03 rectification support differs from the shared input support rule")
        gpu_mask = gpu_geometry & support
    else:
        gpu_mask = gpu_geometry
    gpu[~gpu_mask] = 0
    return Pair(cpu, gpu, cpu_mask, gpu_mask, gpu_black and not np.any(cpu[~cpu_mask]),
                int(np.count_nonzero(cpu_geometry != gpu_geometry)))


def color_statistics(histogram: np.ndarray) -> dict:
    total = int(histogram.sum())
    if not total:
        raise ValueError("CPU/GPU comparison has no commonly valid pixels")
    cumulative = histogram.cumsum()
    return {"mae": float(np.arange(256) @ histogram / total),
            "p95": int(np.searchsorted(cumulative, int(np.ceil(total * .95)))),
            "p99": int(np.searchsorted(cumulative, int(np.ceil(total * .99)))),
            "maximum": int(np.flatnonzero(histogram)[-1])}


def analyze_pair(pair: Pair, expected: np.ndarray) -> tuple[dict, np.ndarray]:
    common = pair.cpu_mask & pair.gpu_mask
    absolute = np.abs(pair.cpu.astype(np.int16) - pair.gpu.astype(np.int16))
    histogram = np.bincount(absolute[common].ravel(), minlength=256)
    errors = color_statistics(histogram)
    mask_diff = int(np.count_nonzero(pair.cpu_mask != pair.gpu_mask))
    cpu_landmarks = c03_fixture.marker_centers(pair.cpu, expected, common)
    gpu_landmarks = c03_fixture.marker_centers(pair.gpu, expected, common)
    distances = np.linalg.norm(cpu_landmarks - gpu_landmarks, axis=1)
    stats = errors | {
        "common_valid_pixels": int(np.count_nonzero(common)), "total_pixels": common.size,
        "cpu_valid_pixels": int(np.count_nonzero(pair.cpu_mask)), "gpu_valid_pixels": int(np.count_nonzero(pair.gpu_mask)),
        "mask_mismatch_pixels": mask_diff, "mask_mismatch_fraction": mask_diff / common.size,
        "geometric_mismatch_pixels": pair.geometric_difference,
        "geometric_mismatch_fraction": pair.geometric_difference / common.size,
        "landmarks": len(distances), "landmark_rms_px": float(np.sqrt(np.mean(distances**2))),
        "landmark_max_px": float(distances.max()), "invalid_black": pair.invalid_black,
    }
    stats["pass"] = (all(stats[key] <= maximum for key, maximum in GATES.items()) and stats["invalid_black"]
                     and stats["geometric_mismatch_fraction"] <= GATES["mask_mismatch_fraction"])
    return stats, histogram


def pixel_contract(render, size: tuple[int, int]) -> dict:
    """Test exact texels, signed translation and half-pixel sampling with independent oracles."""
    width, height = size
    y, x = np.indices((height, width))
    image = np.stack(((7*x + 5*y) % 211, (3*x + 11*y) % 223, (13*x + 2*y) % 241), axis=-1).astype(np.uint8)
    identity, identity_mask = render(image, WarpRequest(size, np.eye(3)), 0)
    translation = np.array([[1., 0, 7], [0, 1., -5], [0, 0, 1.]])
    moved, moved_mask = render(image, WarpRequest(size, translation), 1)
    expected = np.zeros_like(image)
    expected[:-5, 7:] = image[5:, :-7]
    mask = np.zeros((height, width), dtype=bool)
    mask[:-5, 7:] = True

    # A local affine BGR ramp gives exact analytic values at half-grid locations.
    ramp = np.zeros_like(image)
    ry, rx = np.indices((24, 24))
    ramp[:24, :24] = np.stack((20 + 4*rx, 30 + 6*ry, 18 + 4*rx + 4*ry), axis=-1)
    half = WarpRequest(size, np.array([[1., 0, .5], [0, 1., -.5], [0, 0, 1.]]))
    fractional, fractional_mask = render(ramp, half, 2)
    sy, sx = np.indices((20, 20)) + 2
    analytic = np.stack((20 + 4*sx - 2, 30 + 6*sy + 3, 18 + 4*sx + 4*sy), axis=-1)
    half_error = int(np.abs(fractional[2:22, 2:22].astype(np.int16) - analytic).max())
    checks = {
        "identity_exact": bool(np.array_equal(identity, image) and identity_mask.all()),
        "signed_translation_exact": bool(np.array_equal(moved, expected) and np.array_equal(moved_mask, mask)),
        "half_pixel_analytic_max_level_error": half_error,
        "half_pixel_pass": half_error <= 1 and bool(fractional_mask[2:22, 2:22].all()),
    }
    checks["pass"] = all(checks[name] for name in ("identity_exact", "signed_translation_exact", "half_pixel_pass"))
    return checks


def save_worst(directory: Path, pair: Pair) -> None:
    common = pair.cpu_mask & pair.gpu_mask
    errors = np.abs(pair.cpu.astype(np.int16) - pair.gpu.astype(np.int16)).max(axis=2)
    heat = cv2.applyColorMap(np.minimum(errors * 24, 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    heat[~common] = 0
    heat[pair.cpu_mask != pair.gpu_mask] = (255, 255, 0)
    frames = {"worst-cpu.png": pair.cpu, "worst-gpu.png": pair.gpu, "worst-difference.png": heat,
              "worst-mask-xor.png": (pair.cpu_mask != pair.gpu_mask).astype(np.uint8) * 255}
    for name, image in frames.items():
        if not cv2.imwrite(str(directory / name), image):
            raise OSError(f"Could not write {name}")


def mask_difference_sample(pair: Pair, request: WarpRequest) -> list[dict]:
    points = np.argwhere(pair.cpu_mask != pair.gpu_mask)
    sample = []
    for y, x in points[:16]:
        point = request.output_to_source @ [x, y, 1]
        sample.append({"output_xy": [int(x), int(y)], "input_xy_float64": (point[:2] / point[2]).tolist(),
                       "cpu_valid": bool(pair.cpu_mask[y, x]), "gpu_valid": bool(pair.gpu_mask[y, x])})
    return sample


def verify_c03(bundle: Path) -> str:
    manifest = bundle / "SHA256SUMS"
    if manifest.read_text() != day3.evidence_manifest(bundle):
        raise ValueError(f"C03 source checksum mismatch at {bundle}")
    report = read_json(bundle / "result/metrics.json")
    if report["status"] != "PASS" or report["scope"] != "synthetic C03 only":
        raise ValueError("C04 requires a passing synthetic C03 run")
    return day3.digest(manifest)


def compare_clip(backend: NativeWarp, bundle: Path, directory: Path) -> dict:
    seal = verify_c03(bundle)
    dataset, result = bundle / "fixture", bundle / "result"
    meta = read_json(dataset / "metadata.json")
    process = read_json(result / "processing.json")
    if (tuple(meta["image_size_px"]) != backend.size or meta["fps"] != 30 or process["lookahead_frames"] != 15
            or process["crop_zoom"] != 1.12 or process["strength"] != 1.0 or process["frames"] != meta["frame_count"]):
        raise ValueError("C04 expects the audited C03 crop, smoothing and frame profile")
    cal = load_calibration(dataset / "calibration.json", width=backend.size[0], height=backend.size[1], status="synthetic")
    rectifier = c03.Rectifier(cal)
    truth = read_json(dataset / "truth.json")
    world = np.asarray(truth["world_rays"])
    K = rectifier.calibration.K
    zoom = center_zoom(backend.size, process["crop_zoom"])
    directory.mkdir()
    records, total_histogram = [], np.zeros(256, dtype=np.int64)
    worst, worst_pair = None, None
    worst_mask_record, worst_mask = None, None
    worst_mask_samples = []
    inputs = (decode_video(dataset / "raw.mp4", meta["fps"], backend.size), rows(dataset / "frames.csv"),
              rows(result / "orientations.csv"), truth["world_to_camera"])
    for i, entries in enumerate(zip_longest(*inputs)):
        raw, frame, pose, exact = entries
        if any(value is None for value in entries):
            raise ValueError("C04 video and C03 frame, pose and truth counts differ")
        pts = frame_pts_ns(i, meta["fps"])
        if (int(frame["frame_id"]) != i or int(pose["frame_id"]) != i
                or int(frame["container_pts_ns"]) != pts or int(pose["container_pts_ns"]) != pts
                or int(frame["sensor_timestamp_ns"]) != int(pose["timestamp_ns"])):
            raise ValueError("C04 pose and input video timestamps do not align")
        measured, smooth = [np.array([float(pose[f"{name}_{axis}"]) for axis in "wxyz"])
                            for name in ("measured", "smoothed")]
        request = rotation_warp(rectifier.calibration, measured, smooth, zoom=process["crop_zoom"])
        expected_pose = to_rotation_matrix(smooth) @ to_rotation_matrix(measured).T @ np.asarray(exact)
        predicted = world @ expected_pose.T @ K.T @ zoom.T
        expected = predicted[:, :2] / predicted[:, 2:3]
        pair = warp_pair(backend, rectifier, rectifier.apply(raw), request, i)
        stats, histogram = analyze_pair(pair, expected)
        total_histogram += histogram
        record = {"frame_id": i, "timestamp_ns": int(pose["timestamp_ns"]), "container_pts_ns": pts} | stats
        records.append(record)
        if worst is None or (record["maximum"], record["mae"]) > (worst["maximum"], worst["mae"]):
            worst, worst_pair = record, pair
        if worst_mask_record is None or record["mask_mismatch_pixels"] > worst_mask_record["mask_mismatch_pixels"]:
            worst_mask_record, worst_mask = record, pair.cpu_mask != pair.gpu_mask
            worst_mask_samples = mask_difference_sample(pair, request)
    if len(records) != process["frames"] or worst_pair is None:
        raise ValueError("C04 did not compare every C03 frame")
    write_rows(directory / "frames.csv", tuple(records[0]), (r.values() for r in records))
    save_worst(directory, worst_pair)
    if not cv2.imwrite(str(directory / "worst-mask-frame-xor.png"), worst_mask.astype(np.uint8) * 255):
        raise OSError("Could not write the worst mask frame")
    pixels = sum(r["total_pixels"] for r in records)
    return color_statistics(total_histogram) | {
        "frames": len(records), "source_manifest_sha256": seal, "size": list(backend.size), "fps": meta["fps"],
        "R_CI": cal.R_ci.tolist(), "imu_to_camera_offset_ns": cal.imu_to_camera_offset_ns,
        "common_valid_fraction": sum(r["common_valid_pixels"] for r in records) / pixels,
        "mask_mismatch_fraction": sum(r["mask_mismatch_pixels"] for r in records) / pixels,
        "geometric_mismatch_fraction": sum(r["geometric_mismatch_pixels"] for r in records) / pixels,
        "landmark_rms_px": float(np.sqrt(sum(r["landmarks"] * r["landmark_rms_px"]**2 for r in records)
                                         / sum(r["landmarks"] for r in records))),
        "landmark_max_px": max(r["landmark_max_px"] for r in records), "worst_frame": worst,
        "worst_mask_frame": worst_mask_record, "worst_mask_sample": worst_mask_samples,
        "failed_frame_ids": [r["frame_id"] for r in records if not r["pass"]],
        "pass": all(r["pass"] for r in records),
    }


def check_cpu_revision(revision: str) -> None:
    if re.fullmatch(r"[0-9a-f]{40}", revision) is None:
        raise ValueError("Supply the full audited C03 commit SHA")
    for file in CPU_FILES:
        stored = subprocess.check_output(["git", "show", f"{revision}:{file}"])
        if stored != Path(file).read_bytes():
            raise ValueError(f"C03 reference differs from {revision}: {file}")


def run(reference: Path, output: Path, library: Path, *, cpu_revision: str, require_v3d: bool) -> dict:
    check_cpu_revision(cpu_revision)
    reference_seal = verify_c03(reference)
    reference_info = read_json(reference / "fixture/metadata.json")
    if (reference_info["scenario"] != "xyz" or reference_info["frame_count"] != 150
            or reference_info["image_size_px"] != [960, 540]):
        raise ValueError("C04 requires the full 150-frame 960x540 C03 XYZ reference")
    size = (960, 540)
    cv2.setNumThreads(1)
    with TemporaryDirectory(prefix="evs-c04-fixtures-") as inputs, NativeWarp(library, size, require_v3d=require_v3d) as backend:
        renderer = backend.renderer
        graphics = backend.graphics_info
        geometry = pixel_contract(lambda frame, request, i: gpu_warp(backend, frame, request, i), size)
        with staged_directory(output) as stage:
            reports = {}
            for case in c03_fixture.SCENARIOS:
                source = reference if case == "xyz" else Path(inputs) / case
                if case != "xyz":
                    demo = day3c_cpu.demo(source, scenario=case, offset_us=7250, size=size, seconds=2, seed=16)
                    if demo["status"] != "PASS":
                        raise ValueError(f"C03 generated fixture {case} did not pass")
                reports[case] = compare_clip(backend, source, stage / case)
                print(f"{case}: {reports[case]['frames']} frames {'PASS' if reports[case]['pass'] else 'FAIL'}", flush=True)
            worst = max(reports, key=lambda case: (reports[case]["maximum"], reports[case]["worst_frame"]["mae"]))
            report = {
                "status": "PASS" if geometry["pass"] and all(r["pass"] for r in reports.values()) else "FAIL",
                "scope": "synthetic offline pre-encode warp parity", "renderer": renderer, "graphics_info": graphics,
                "software_renderer": any(s in renderer.lower() for s in ("llvmpipe", "softpipe", "swrast", "software")),
                "cpu_reference_commit": cpu_revision, "cpu_reference_manifest_sha256": reference_seal,
                "git": profile_git_state(), "native_library_sha256": day3.digest(library),
                "criteria_sha256": day3.digest(Path("docs/DAY3C_C04.md")), "gates": GATES,
                "geometry_contract": geometry, "cases": reports, "worst_case": worst,
            }
            write_json(stage / "parity.json", report)
            fields = ("case", "frames", "mae", "p95", "p99", "maximum", "mask_mismatch_fraction",
                      "geometric_mismatch_fraction", "landmark_rms_px", "landmark_max_px", "pass")
            write_rows(stage / "summary.csv", fields, ((case, *(r[key] for key in fields[1:])) for case, r in reports.items()))
            (stage / "SHA256SUMS").write_text(day3.evidence_manifest(stage), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--cpu-revision", required=True)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-v3d", action="store_true")
    args = parser.parse_args()
    if (args.output.resolve().is_relative_to(args.reference.resolve())
            or any((p / "SHA256SUMS").is_file() for p in args.output.resolve().parents)):
        parser.exit(1, "C04 output must be outside sealed source evidence\n")
    try:
        report = run(args.reference, args.output, args.library, cpu_revision=args.cpu_revision, require_v3d=args.require_v3d)
    except (OSError, ValueError, RuntimeError, KeyError, cv2.error, subprocess.CalledProcessError) as error:
        parser.exit(1, f"C04 warp parity could not complete: {error}\n")
    print(f"{report['status']} {args.output / 'parity.json'} ({report['renderer']})")
    if report["status"] != "PASS":
        parser.exit(1)


if __name__ == "__main__":
    main()
