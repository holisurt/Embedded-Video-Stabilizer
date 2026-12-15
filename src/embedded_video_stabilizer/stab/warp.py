"""Backend-independent pixel geometry and the OpenCV reference warp."""

from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import ArrayLike, NDArray

from embedded_video_stabilizer.calibration import Calibration
from embedded_video_stabilizer.stab.orientation import to_rotation_matrix
from embedded_video_stabilizer.sync import integer


@dataclass(frozen=True)
class WarpRequest:
    """Forward source-to-output homography in rectified pixel-center coordinates."""

    image_size_px: tuple[int, int]
    source_to_output: NDArray[np.float64]

    def __post_init__(self) -> None:
        width, height = (integer(d, "Image size (px)") for d in self.image_size_px)
        matrix = np.array(self.source_to_output, dtype=float, copy=True)
        if width <= 0 or height <= 0:
            raise ValueError("Image size must be positive")
        if (matrix.shape != (3, 3) or not np.isfinite(matrix).all()
                or np.linalg.matrix_rank(matrix) != 3):
            raise ValueError("Warp requires a finite invertible 3 by 3 homography")
        matrix.setflags(write=False)
        object.__setattr__(self, "source_to_output", matrix)

    @property
    def output_to_source(self) -> NDArray[np.float64]:
        return np.linalg.inv(self.source_to_output)


def center_zoom(image_size_px: tuple[int, int], zoom: float) -> NDArray[np.float64]:
    width, height = image_size_px
    if width <= 0 or height <= 0 or not np.isfinite(zoom) or zoom < 1:
        raise ValueError("Crop requires a positive size and finite zoom of at least one")
    cx, cy = (width - 1) / 2, (height - 1) / 2
    return np.array([[zoom, 0, (1-zoom)*cx], [0, zoom, (1-zoom)*cy], [0, 0, 1]])


class CenteredRollWarp:
    """Square-pixel optical-axis approximation used by the experimental roll modes."""

    def __init__(self, size: tuple[int, int], zoom: float) -> None:
        self.size = size
        self.zoom = center_zoom(size, zoom)
        self.center = np.eye(3)
        self.center[:2, 2] = (np.asarray(size)-1)/2
        self.inverse_center = np.linalg.inv(self.center)

    def request(self, measured: ArrayLike, smoothed: ArrayLike) -> WarpRequest:
        rotation = to_rotation_matrix(smoothed) @ to_rotation_matrix(measured).T
        return WarpRequest(self.size, self.zoom @ self.center @ rotation @ self.inverse_center)


def rotation_warp(
    calibration: Calibration, measured_wxyz: ArrayLike, smoothed_wxyz: ArrayLike, *, zoom: float
) -> WarpRequest:
    calibration.require_rectified()
    K = calibration.K
    measured = to_rotation_matrix(measured_wxyz)
    smoothed = to_rotation_matrix(smoothed_wxyz)
    homography = K @ smoothed @ measured.T @ np.linalg.inv(K)
    crop = center_zoom(calibration.image_size_px, zoom)
    return WarpRequest(calibration.image_size_px, crop @ homography)


def warp_cpu(
    frame: NDArray[np.uint8], request: WarpRequest
) -> tuple[NDArray[np.uint8], NDArray[np.bool_]]:
    """Bilinear warp. True mask pixels have inverse coordinates in the source."""
    width, height = request.image_size_px
    if (
        frame.dtype != np.uint8 or frame.shape[:2] != (height, width)
        or (frame.ndim != 2 and (frame.ndim != 3 or frame.shape[2] != 3))
    ):
        raise ValueError("Warp expects a matching uint8 grayscale or BGR frame")
    inverse = request.output_to_source
    output = cv2.warpPerspective(
        frame, inverse, (width, height), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
        borderMode=cv2.BORDER_CONSTANT, borderValue=0,
    )
    x, y = np.arange(width)[None, :], np.arange(height)[:, None]
    w = inverse[2, 0]*x + inverse[2, 1]*y + inverse[2, 2]
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        sx = (inverse[0, 0]*x + inverse[0, 1]*y + inverse[0, 2]) / w
        sy = (inverse[1, 0]*x + inverse[1, 1]*y + inverse[1, 2]) / w
    # Allow round-off on the boundary of mathematically exact transforms.
    valid = (sx >= -1e-9) & (sx <= width-1+1e-9) & (sy >= -1e-9) & (sy <= height-1+1e-9)
    output[~valid] = 0
    return output, valid
