"""Deterministic CPU/GLES comparisons and processed H.264 lineage checks."""

from pathlib import Path

import cv2
import numpy as np

from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import decode_video, write_json
from embedded_video_stabilizer.stab.orientation import from_rotation_vector, multiply, to_rotation_matrix
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, warp_cpu

GATES = {
    "valid_mae_max": 0.75, "valid_p99_max": 4, "valid_max": 12,
    "mask_agreement_min": 0.9999, "marker_error_px_max": 0.35,
}


def marker_scene(size: tuple[int, int]) -> tuple[np.ndarray, tuple[int, int]]:
    width, height = size
    y, x = np.indices((height, width))
    stripes = ((x//13 + y//18) % 2 * 145 + 32).astype(np.uint8)
    frame = np.stack((stripes, (x*3 % 210).astype(np.uint8), (y*2 % 150).astype(np.uint8)), axis=-1)
    marker = (width//3, height//3)
    cv2.circle(frame, marker, max(8, min(size)//36), (255, 0, 255), -1)
    return frame, marker


def marker_center(frame: np.ndarray) -> np.ndarray:
    b, g, r = (frame[..., i].astype(np.int16) for i in range(3))
    y, x = np.nonzero((b-g > 90) & (r-g > 175))
    if len(x) < 10:
        raise ValueError("Magenta diagnostic marker is absent")
    return np.array([x.mean(), y.mean()])


def validate_geometry(
    library: Path, size: tuple[int, int], target: Path, *, require_v3d: bool,
) -> dict:
    target.mkdir(parents=True, exist_ok=False)
    frame, marker = marker_scene(size)
    source = cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA)
    cx, cy = ((dim-1)/2 for dim in size)
    focal = size[0] * 0.85
    K = np.array([[focal, 0, cx], [0, focal, cy], [0, 0, 1]])
    K_inv = np.linalg.inv(K)
    roll = from_rotation_vector((0, 0, 0.11))
    pitch = from_rotation_vector((0.08, 0, 0))
    yaw = from_rotation_vector((0, -0.085, 0))
    cases = {
        "identity": np.eye(3),
        "translate": np.array([[1, 0, 23], [0, 1, 11], [0, 0, 1]]),
        "roll": K @ to_rotation_matrix(roll) @ K_inv,
        "pitch": K @ to_rotation_matrix(pitch) @ K_inv,
        "yaw": K @ to_rotation_matrix(yaw) @ K_inv,
        "combined": K @ to_rotation_matrix(multiply(yaw, multiply(pitch, roll))) @ K_inv,
        "crop": center_zoom(size, 1.15),
        "fractional_border": np.array([[1, 0, -12.5], [0, 1, 8.25], [0, 0, 1]]),
    }
    results = {}
    with NativeWarp(library, size, require_v3d=require_v3d) as backend:
        renderer = backend.renderer
        graphics = backend.graphics_info
        for fid, (name, matrix) in enumerate(cases.items()):
            request = WarpRequest(size, matrix)
            reference, cpu_mask = warp_cpu(frame, request)
            warped, _ = backend.process(source, request, frame_id=fid)
            gpu_mask = warped[..., 3] == 255
            gpu_bgr = warped[..., :3]
            common_valid = cpu_mask & gpu_mask
            err = np.abs(gpu_bgr.astype(np.int16) - reference.astype(np.int16))[common_valid]
            analytic = None
            if name in ("translate", "identity"):
                step = matrix[:2, 2]
                analytic = float(np.linalg.norm(marker_center(gpu_bgr) - (np.array(marker) + step)))
            metrics = {
                "pixel_mae": float(err.mean()), "pixel_p99": float(np.percentile(err, 99)),
                "pixel_max": int(err.max()), "mask_agreement": float((gpu_mask == cpu_mask).mean()),
                "marker_error_px": float(np.linalg.norm(marker_center(gpu_bgr) - marker_center(reference))),
                "analytic_marker_error_px": analytic,
                "invalid_pixels_black": not bool(np.any(gpu_bgr[~gpu_mask])),
            }
            metrics["pass"] = (
                metrics["pixel_mae"] <= GATES["valid_mae_max"]
                and metrics["pixel_p99"] <= GATES["valid_p99_max"]
                and metrics["pixel_max"] <= GATES["valid_max"]
                and metrics["mask_agreement"] >= GATES["mask_agreement_min"]
                and metrics["marker_error_px"] <= GATES["marker_error_px_max"]
                and (analytic is None or analytic <= GATES["marker_error_px_max"])
                and metrics["invalid_pixels_black"]
                and (name != "identity" or metrics["pixel_max"] == 0)
            )
            results[name] = metrics
            if name in ("combined", "translate"):
                comparison = np.hstack((reference, gpu_bgr))
                if not cv2.imwrite(str(target / f"{name}_cpu_gpu.png"), comparison):
                    raise OSError("Could not write GPU comparison")
    report = {"renderer": renderer, "graphics_info": graphics, "size_px": list(size), "gates": GATES, "cases": results,
              "acceptance": "PASS" if all(case["pass"] for case in results.values()) else "FAIL"}
    write_json(target / "equivalence.json", report)
    return report


def encode_marker(library: Path, size: tuple[int, int], target: Path, *, fps: int, bitrate: int) -> dict:
    target.mkdir(parents=True, exist_ok=False)
    raw, marker = marker_scene(size)
    source = cv2.cvtColor(raw, cv2.COLOR_BGR2BGRA)
    dx, dy = 36, 18
    transform = WarpRequest(size, [[1, 0, dx], [0, 1, dy], [0, 0, 1]])
    output = target / "marker.mp4"
    with NativeWarp(library, size) as gpu, HardwareEncoder(output, size, fps=fps, bitrate=bitrate) as encoder:
        for fid in range(30):
            warped, _ = gpu.process(source, transform, frame_id=fid)
            encoder.submit(warped)
        renderer = gpu.renderer
    encoded = verify_video(output, size=size, fps=fps, frames=30)
    errors = [float(np.linalg.norm(marker_center(decoded) - (np.array(marker) + [dx, dy])))
              for decoded in decode_video(output, fps, size)]
    report = {"renderer": renderer, "actual_shift_px": [dx, dy], "encoding": encoded,
              "decoder_count": len(errors), "max_marker_error_px": max(errors),
              "acceptance": "PASS" if len(errors) == 30 and max(errors) <= 3 else "FAIL"}
    write_json(target / "marker.json", report)
    return report
