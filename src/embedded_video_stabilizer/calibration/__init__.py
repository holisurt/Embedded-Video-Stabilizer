"""Validate calibration records used by offline and device pipelines."""

from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.imu import GyroBias
from embedded_video_stabilizer.stab.orientation import rotation_matrix


@dataclass(frozen=True)
class CalibrationProvenance:
    session_id: str
    source: str
    gyro_bias_source: str


@dataclass(frozen=True)
class Calibration:
    image_size_px: tuple[int, int]
    K: NDArray[np.float64]
    D: tuple[float, ...]
    distortion_model: Literal["rectified", "opencv"]
    R_ci: NDArray[np.float64]
    bias: GyroBias
    imu_to_camera_offset_ns: int
    status: Literal["synthetic", "measured", "experimental"]
    provenance: CalibrationProvenance
    rolling_shutter_readout_ns: int | None

    def require_rectified(self) -> None:
        if self.distortion_model != "rectified":
            raise ValueError("Rotation-only CPU warp requires rectified input pixels and intrinsics")


def _numeric_vector(value: object, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(type(item) in (int, float) and isfinite(item) for item in value)
    )


def _matrix(record: dict, name: str) -> NDArray[np.float64]:
    matrix = record.get(name)
    if not isinstance(matrix, list) or len(matrix) != 3 or not all(
        _numeric_vector(row, 3) for row in matrix
    ):
        raise ValueError(f"Calibration {name} must be a finite 3 by 3 matrix")
    array = np.array(matrix, dtype=float)
    array.setflags(write=False)
    return array


def validate_calibration(
    record: dict, *, width: int, height: int, status: Literal["synthetic", "measured"]
) -> Calibration:
    if (
        status not in ("synthetic", "measured")
        or not isinstance(record, dict)
        or type(record.get("schema_version")) is not int
        or record["schema_version"] != 1
        or record.get("status") != status
    ):
        raise ValueError(f"Pipeline requires a {status} calibration (schema version 1)")
    image_size = record.get("image_size_px")
    if image_size != [width, height] or any(type(d) is not int or d <= 0 for d in image_size):
        raise ValueError("Calibration resolution must be positive and match the configured frame size")
    K = _matrix(record, "K")
    if (K[0, 0] <= 0 or K[1, 1] <= 0 or np.linalg.matrix_rank(K) != 3
            or not np.array_equal(K[2], [0, 0, 1]) or K[1, 0] != 0):
        raise ValueError("Calibration K must be an invertible pinhole matrix with positive focal lengths")
    R_ci = _matrix(record, "R_ci")
    rotation_matrix(R_ci)
    distortion = record.get("D")
    if (
        not isinstance(distortion, list)
        or len(distortion) not in {4, 5, 8, 12, 14}
        or not _numeric_vector(distortion, len(distortion))
    ):
        raise ValueError("Calibration D must be a finite OpenCV distortion vector")
    # In legacy records an all-zero OpenCV vector denotes the pinhole case.
    model = record.get("distortion_model", "opencv" if any(distortion) else "rectified")
    if model not in ("rectified", "opencv") or (model == "rectified" and any(distortion)):
        raise ValueError("Distortion model must agree with the supplied coefficients")
    if not _numeric_vector(record.get("gyro_bias_rad_s"), 3):
        raise ValueError("Calibration gyroscope bias must contain three finite values")
    offset = record.get("imu_to_camera_offset_ns")
    if type(offset) is not int:
        raise ValueError("Calibration time offset must be an integer number of nanoseconds")
    readout = record.get("rolling_shutter_readout_ns")
    if readout is not None and (type(readout) is not int or readout < 0):
        raise ValueError("Calibration readout time must be a nonnegative integer")
    origin = record.get("provenance")
    fields = ("session_id", "source", "gyro_bias_source")
    if not isinstance(origin, dict) or any(
        not isinstance(origin.get(field), str) or not origin[field].strip() for field in fields
    ):
        raise ValueError("Calibration provenance requires session_id, source and gyro_bias_source")
    provenance = CalibrationProvenance(*(origin[field] for field in fields))
    bias = GyroBias(tuple(record["gyro_bias_rad_s"]), provenance.gyro_bias_source)
    return Calibration(tuple(image_size), K, tuple(distortion), model, R_ci, bias, offset,
                       status, provenance, readout)


def load_calibration(
    path: Path, *, width: int, height: int, status: Literal["synthetic", "measured"]
) -> Calibration:
    with path.open(encoding="utf-8") as source:
        return validate_calibration(json.load(source), width=width, height=height, status=status)


def load_measured_calibration(path: Path, *, width: int, height: int) -> dict:
    """Keep the original measured guard's dictionary return contract."""
    with path.open(encoding="utf-8") as source:
        record = json.load(source)
    validate_calibration(record, width=width, height=height, status="measured")
    return record
