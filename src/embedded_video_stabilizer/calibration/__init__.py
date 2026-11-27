"""Load measured calibration before a hardware pipeline starts."""

import json
from math import isfinite
from pathlib import Path


def _numeric_vector(value: object, length: int) -> bool:
    return (
        isinstance(value, list)
        and len(value) == length
        and all(type(item) in (int, float) and isfinite(item) for item in value)
    )


def load_measured_calibration(path: Path, *, width: int, height: int) -> dict:
    """Require a measured, complete calibration for the configured frame size."""
    with path.open(encoding="utf-8") as source:
        record = json.load(source)
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != 1
        or record.get("status") != "measured"
    ):
        raise ValueError("Hardware requires a measured calibration (schema version 1)")
    image_size = record.get("image_size_px")
    if (
        image_size != [width, height]
        or any(type(dimension) is not int for dimension in image_size)
    ):
        raise ValueError("Calibration resolution must match the configured frame size")
    for name in ("K", "R_ci"):
        matrix = record.get(name)
        if not isinstance(matrix, list) or len(matrix) != 3 or not all(
            _numeric_vector(row, 3) for row in matrix
        ):
            raise ValueError(f"Calibration {name} must be a finite 3 by 3 matrix")
    distortion = record.get("D")
    if (
        not isinstance(distortion, list)
        or len(distortion) not in {4, 5, 8, 12, 14}
        or not _numeric_vector(distortion, len(distortion))
    ):
        raise ValueError("Calibration D must be a finite OpenCV distortion vector")
    if not _numeric_vector(record.get("gyro_bias_rad_s"), 3):
        raise ValueError("Calibration gyroscope bias must contain three finite values")
    if type(record.get("imu_to_camera_offset_ns")) is not int:
        raise ValueError("Calibration time offset must be an integer number of nanoseconds")
    readout = record.get("rolling_shutter_readout_ns")
    if readout is not None and (type(readout) is not int or readout < 0):
        raise ValueError("Calibration readout time must be a nonnegative integer")
    return record
