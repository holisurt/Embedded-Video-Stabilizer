"""Offline CPU reference for rotation-only camera stabilization on three axes."""

from dataclasses import replace
from itertools import zip_longest
from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.calibration import Calibration
from embedded_video_stabilizer.imu import IMU_GAP_NS
from embedded_video_stabilizer.recording import (
    SOFTWARE_ENCODER, ReplayDataset, decode_video, frame_pts_ns, software_writer, staged_directory,
    write_json, write_rows,
)
from embedded_video_stabilizer.stab.orientation import OrientationTrajectory, integrate_gyro
from embedded_video_stabilizer.stab.smoothing import OrientationSmoother
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, rotation_warp, warp_cpu

Image = NDArray[np.uint8]
Mask = NDArray[np.bool_]


def frame_orientations(replay: ReplayDataset) -> OrientationTrajectory:
    if any(b - a >= IMU_GAP_NS for a, b in zip(replay.gyro.timestamps_ns, replay.gyro.timestamps_ns[1:])):
        raise ValueError("C03 cannot integrate across an IMU gap of 10 ms or more")
    cal = replay.calibration
    track = integrate_gyro(replay.gyro, replay.alignment, R_ci=cal.R_ci, bias=cal.bias)
    return track.at(replay.frame_timestamps_ns, clock=replay.alignment.camera, max_gap_ns=replay.max_frame_gap_ns)


class Rectifier:
    """Undistort to the original K and keep the source support of bilinear sampling."""

    def __init__(self, calibration: Calibration) -> None:
        self.maps = None
        self.support = None
        if calibration.distortion_model == "opencv" and any(calibration.D):
            size = calibration.image_size_px
            K = calibration.K
            x, y = cv2.initUndistortRectifyMap(K, np.asarray(calibration.D), None, K, size, cv2.CV_32FC1)
            self.maps = x, y
            self.support = ((x >= 0) & (x <= size[0] - 1) & (y >= 0) & (y <= size[1] - 1)).astype(np.float32)
        self.calibration = replace(calibration, distortion_model="rectified", D=(0.,) * 5)

    def apply(self, frame: Image) -> Image:
        if self.maps is None:
            return frame
        rectified = cv2.remap(frame, *self.maps, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        rectified[self.support == 0] = 0
        return rectified

    def warp(self, rectified: Image, request: WarpRequest) -> tuple[Image, Mask]:
        output, valid = warp_cpu(rectified, request)
        if self.support is not None:
            mapped = cv2.warpPerspective(self.support, request.output_to_source, request.image_size_px,
                                        flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                                        borderMode=cv2.BORDER_CONSTANT)
            valid &= mapped >= 1.0
            output[~valid] = 0
        return output, valid


def comparison_video(directory: Path, fps: int, size: tuple[int, int], common: Mask, count: int,
                     *, synthetic: bool) -> None:
    width, height = size
    banner_height = 36
    banner = np.full((banner_height, 2 * width, 3), 28, dtype=np.uint8)
    prefix = "Synthetic  |  " if synthetic else ""
    for x, label in ((12, "Raw, rectified"), (width + 12, "Stabilized XYZ")):
        cv2.putText(banner, prefix + label, (x, 24), cv2.FONT_HERSHEY_SIMPLEX, .54, (245, 245, 245), 1, cv2.LINE_AA)
    paths = [directory / n for n in ("raw-reference.mp4", "stabilized.mp4")]
    size_out = (2 * width, height + banner_height)
    with software_writer(directory / "comparison.mp4", fps, size_out) as writer:
        for before, after in zip(*(decode_video(p, fps, size) for p in paths), strict=True):
            before[~common] = 0
            after[~common] = 0
            writer.write(np.vstack((banner, np.hstack((before, after)))))
    if sum(1 for _ in decode_video(directory / "comparison.mp4", fps, size_out)) != count:
        raise ValueError("Encoded comparison has an unexpected frame count")


def stabilize(replay: ReplayDataset, raw_video: Path, target: Path, *, fps: int,
              lookahead: int = 15, strength: float = 1.0, zoom: float = 1.12) -> dict:
    """Replay one input into matching cropped raw and stabilized views with common support."""
    measured = frame_orientations(replay)
    smoother = OrientationSmoother(lookahead_frames=lookahead, strength=strength, queue_capacity=lookahead + 1)
    plan = [p for q in measured.quaternions if (p := smoother.push(q)) is not None]
    plan.extend(smoother.drain())
    rectifier = Rectifier(replay.calibration)
    size = replay.calibration.image_size_px
    raw_warp = WarpRequest(size, center_zoom(size, zoom))
    ledger = []
    with staged_directory(target) as stage:
        common = np.ones((size[1], size[0]), dtype=bool)
        with (software_writer(stage / "raw-reference.mp4", fps, size) as raw_writer,
              software_writer(stage / "stabilized.mp4", fps, size) as stabilized_writer):
            for i, (frame, p) in enumerate(zip_longest(decode_video(raw_video, fps, size), plan)):
                if frame is None or p is None or p.frame_id != i:
                    raise ValueError("C03 video frames and timestamped poses must have identical lineage")
                rectified = rectifier.apply(frame)
                before, before_mask = rectifier.warp(rectified, raw_warp)
                request = rotation_warp(rectifier.calibration, p.measured, p.smoothed, zoom=zoom)
                after, after_mask = rectifier.warp(rectified, request)
                raw_writer.write(before)
                stabilized_writer.write(after)
                common &= before_mask & after_mask
                ledger.append((i, measured.timestamps_ns[i], frame_pts_ns(i, fps), *p.measured, *p.smoothed,
                               float((~before_mask).mean()), float((~after_mask).mean())))
        if not common.any():
            raise ValueError("C03 comparison requires a nonempty common valid image region")
        if not cv2.imwrite(str(stage / "common-valid-mask.png"), common.astype(np.uint8) * 255):
            raise OSError("Could not save the C03 common mask")
        comparison_video(stage, fps, size, common, len(plan), synthetic=replay.calibration.status == "synthetic")
        write_rows(stage / "orientations.csv", (
            "frame_id", "timestamp_ns", "container_pts_ns", *(f"measured_{axis}" for axis in "wxyz"),
            *(f"smoothed_{axis}" for axis in "wxyz"), "raw_invalid_fraction", "stabilized_invalid_fraction",
        ), ledger)
        losses = np.asarray([r[-2:] for r in ledger])
        report = {
            "status": replay.calibration.status, "session_id": replay.metadata["session_id"],
            "source": replay.metadata.get("source"), "encoding": SOFTWARE_ENCODER, "frames": len(plan), "fps": fps,
            "image_size_px": list(size), "input_distortion_model": replay.calibration.distortion_model,
            "rectified_K": rectifier.calibration.K.tolist(), "imu_to_camera_offset_ns": replay.alignment.imu_to_camera_offset_ns,
            "lookahead_frames": lookahead, "strength": strength, "crop_zoom": zoom,
            "nominal_crop_area_loss_fraction": 1 - zoom ** -2, "common_valid_fraction": float(common.mean()),
            "raw_invalid_fraction_mean": float(losses[:, 0].mean()),
            "raw_invalid_fraction_max": float(losses[:, 0].max()),
            "stabilized_invalid_fraction_mean": float(losses[:, 1].mean()),
            "stabilized_invalid_fraction_max": float(losses[:, 1].max()),
        }
        write_json(stage / "processing.json", report)
    return report
