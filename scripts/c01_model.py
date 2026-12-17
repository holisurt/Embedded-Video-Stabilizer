"""OpenCV pinhole intrinsics for C01 at the accepted Prototype V1 image geometry."""

from dataclasses import dataclass
from itertools import combinations
from math import isfinite

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.temporary_rig import SIZE

PATTERN = (9, 6)  # Inner corner columns, rows.
FIT_VIEWS = 20
HOLDOUT_VIEWS = 8
OUTER_REGIONS = ("top_left", "top_right", "bottom_left", "bottom_right")
LIMITS = {
    "fit_rms_px": .50, "fit_worst_view_rms_px": .80,
    "holdout_rms_px": .65, "holdout_worst_view_rms_px": 1.0, "holdout_p95_px": 1.2,
    "fit_grid_cells": 20, "holdout_grid_cells": 14, "fit_tilt_deg": 15,
    "holdout_tilt_deg": 10, "holdout_min_view_separation_px": 12,
    "fit_small_max_area_fraction": .12, "fit_large_min_area_fraction": .20,
    "min_focal_ratio": .90, "max_focal_ratio": 1.10,
}


@dataclass(frozen=True)
class View:
    image: str
    corners: NDArray[np.float32]


def board_points(square_mm: float) -> NDArray[np.float32]:
    if not isfinite(square_mm) or not 10 <= square_mm <= 40:
        raise ValueError("Use a measured square pitch between 10 and 40 mm")
    cols, rows = PATTERN
    points = np.zeros((cols * rows, 3), dtype=np.float32)
    grid = np.indices((rows, cols))
    points[:, :2] = grid[::-1].reshape(2, -1).T * square_mm
    return points


def detect(image: NDArray[np.uint8]) -> NDArray[np.float32] | None:
    width, height = SIZE
    if image.shape != (height, width, 3) or image.dtype != np.uint8:
        raise ValueError("Expected the original 960x540 BGR camera image")
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    found, corners = cv2.findChessboardCornersSB(gray, PATTERN, flags=cv2.CALIB_CB_NORMALIZE_IMAGE)
    if not found:
        return None
    return checked_corners(corners)


def checked_corners(corners: NDArray[np.float32]) -> NDArray[np.float32]:
    array = np.asarray(corners, dtype=np.float32).reshape(-1, 2)
    width, height = SIZE
    if (len(array) != PATTERN[0] * PATTERN[1] or not np.isfinite(array).all()
            or np.any(array < 0) or np.any(array > (width - 1, height - 1))):
        raise ValueError("Expected one complete in-frame checkerboard corner grid")
    return array


def model_gates(K: NDArray[np.float64], D: NDArray[np.float64]) -> list[str]:
    width, height = SIZE
    if (K.shape != (3, 3) or D.shape != (5,) or not np.isfinite(K).all() or not np.isfinite(D).all()
            or tuple(K[2]) != (0, 0, 1) or K[0, 1] != 0 or K[1, 0] != 0):
        return ["Invalid five-coefficient zero-skew OpenCV model"]
    fx, fy = K[0, 0], K[1, 1]
    if (not .4 * width <= fx <= 2 * width or not .4 * width <= fy <= 2 * width
            or not LIMITS["min_focal_ratio"] <= fx / fy <= LIMITS["max_focal_ratio"]
            or not .25 * width <= K[0, 2] <= .75 * width
            or not .25 * height <= K[1, 2] <= .75 * height):
        return ["Focal lengths or principal point outside the C01 plausibility bounds"]
    return []


def view_metrics(view: View, points: NDArray[np.float32], K: NDArray[np.float64], D: NDArray[np.float64],
                 rvec: NDArray[np.float64], tvec: NDArray[np.float64],
                 score_mask: NDArray[np.bool_]) -> tuple[dict, NDArray[np.float64]]:
    rotation, _ = cv2.Rodrigues(rvec)
    depths = (points @ rotation.T + tvec.reshape(3))[:, 2]
    if (depths <= 0).any() or not np.isfinite(depths).all():
        raise ValueError(f"Invalid board depths in {view.image}")
    projected, _ = cv2.projectPoints(points, rvec, tvec, K, D)
    residuals = np.linalg.norm(projected.reshape(-1, 2)[score_mask] - view.corners[score_mask], axis=1)
    if not np.isfinite(residuals).all():
        raise ValueError(f"Non-finite reprojection residual in {view.image}")
    normal = rotation[:, 2].copy()
    if normal[2] < 0:
        normal *= -1
    tilt = np.degrees(np.arctan2(normal[:2], normal[2]))
    hull = cv2.convexHull(view.corners)
    return {
        "image": view.image, "rms_px": float(np.sqrt(np.mean(residuals**2))),
        "max_px": float(residuals.max()), "scored_corners": len(residuals),
        "board_normal_tilt_x_y_deg": tilt.tolist(), "board_center_depth_mm": float(depths.mean()),
        "inner_corner_hull_area_fraction": cv2.contourArea(hull) / (SIZE[0] * SIZE[1]),
        "rvec_board_to_camera_rad": rvec.ravel().tolist(), "tvec_board_origin_camera_mm": tvec.ravel().tolist(),
    }, residuals


def coverage(views: list[View]) -> dict:
    xy = np.concatenate([view.corners for view in views]) / np.asarray(SIZE)
    cells = sorted({tuple(cell) for cell in np.floor(xy * (6, 4)).astype(int).tolist()})
    left, right = xy[:, 0] <= .15, xy[:, 0] >= .85
    top, bottom = xy[:, 1] <= .18, xy[:, 1] >= .82
    return {"occupied_cells_6x4_xy": cells, "occupied_cell_count": len(cells),
            "outer_corner_regions": dict(zip(OUTER_REGIONS,
                                            (bool(mask.any()) for mask in (left & top, right & top,
                                                                          left & bottom, right & bottom))))}


def summarize(views: list[View], metrics: list[tuple[dict, NDArray[np.float64]]], *, holdout: bool) -> dict:
    per_view, errors = zip(*metrics, strict=True)
    residuals = np.concatenate(errors)
    tilts = np.asarray([row["board_normal_tilt_x_y_deg"] for row in per_view])
    areas = [row["inner_corner_hull_area_fraction"] for row in per_view]
    role = "holdout" if holdout else "fit"
    rms = float(np.sqrt(np.mean(residuals**2)))
    p95 = float(np.percentile(residuals, 95))
    worst = max(row["rms_px"] for row in per_view)
    footprint = coverage(views)
    failures = []
    if rms > LIMITS[f"{role}_rms_px"] or worst > LIMITS[f"{role}_worst_view_rms_px"]:
        failures.append(f"{role} reprojection RMS exceeds the overall or per-view gate")
    if footprint["occupied_cell_count"] < LIMITS[f"{role}_grid_cells"] or not all(footprint["outer_corner_regions"].values()):
        failures.append(f"{role} inner corners lack image grid or extreme-corner coverage")
    threshold = LIMITS[f"{role}_tilt_deg"]
    tilt_counts = np.stack(((tilts <= -threshold).sum(axis=0), (tilts >= threshold).sum(axis=0)), axis=1)
    if (tilt_counts < (1 if holdout else 2)).any():
        failures.append(f"{role} board normals lack signed tilt diversity on both axes")
    if holdout:
        if p95 > LIMITS["holdout_p95_px"]:
            failures.append("Held-out scored corner P95 exceeds the gate")
    elif min(areas) > LIMITS["fit_small_max_area_fraction"] or max(areas) < LIMITS["fit_large_min_area_fraction"]:
        failures.append("Fit views lack both small and large checkerboard footprints")
    return {"rms_px": rms, "p95_px": p95, "worst_view_rms_px": worst, "scored_corners": len(residuals),
            "coverage": footprint, "view_metrics": list(per_view), "failed_gates": failures,
            "tilt_threshold_deg": threshold, "tilt_counts_xy_negative_positive": tilt_counts.tolist(),
            "hull_area_fraction_min_max": [min(areas), max(areas)]}


def fit(views: list[View], square_mm: float) -> tuple[dict, dict]:
    if len(views) != FIT_VIEWS:
        raise ValueError(f"C01 fit requires exactly {FIT_VIEWS} selected views")
    points = board_points(square_mm)
    views = [View(view.image, checked_corners(view.corners)) for view in views]
    _, K, D, rotations, translations = cv2.calibrateCamera(
        [points] * len(views), [view.corners for view in views], SIZE, None, None,
    )
    D = D.reshape(-1)
    invalid = model_gates(K, D)
    if invalid and (not np.isfinite(K).all() or not np.isfinite(D).all()):
        raise ValueError(invalid[0])
    mask = np.ones(len(points), dtype=bool)
    metrics = [view_metrics(view, points, K, D, rvec, tvec, mask)
               for view, rvec, tvec in zip(views, rotations, translations, strict=True)]
    report = summarize(views, metrics, holdout=False)
    report["failed_gates"].extend(invalid)
    return {"K": K.tolist(), "D": D.tolist()}, report


def pose_distance(first: NDArray[np.float32], second: NDArray[np.float32]) -> float:
    # The unmarked 9x6 inner pattern permits a 180-degree index reversal.
    return min(float(np.sqrt(np.mean(np.sum((first - other)**2, axis=1))))
               for other in (second, second[::-1]))


def validate(views: list[View], fit_views: list[View], square_mm: float, model: dict) -> dict:
    if len(views) != HOLDOUT_VIEWS or len(fit_views) != FIT_VIEWS:
        raise ValueError("Expected all eight holdout views and all twenty frozen fit views")
    points = board_points(square_mm)
    views = [View(view.image, checked_corners(view.corners)) for view in views]
    reference = [checked_corners(view.corners) for view in fit_views]
    K, D = np.asarray(model["K"], dtype=np.float64), np.asarray(model["D"], dtype=np.float64)
    if model_gates(K, D):
        raise ValueError("The frozen intrinsics fail the C01 model gates")
    score_mask = (np.indices((PATTERN[1], PATTERN[0])).sum(axis=0).ravel() % 2) == 1
    metrics = []
    for view in views:
        success, rvec, tvec = cv2.solvePnP(points[~score_mask], view.corners[~score_mask], K, D,
                                           flags=cv2.SOLVEPNP_ITERATIVE)
        if not success:
            raise ValueError(f"Could not estimate the independent holdout pose for {view.image}")
        metrics.append(view_metrics(view, points, K, D, rvec, tvec, score_mask))
    report = summarize(views, metrics, holdout=True)
    to_fit = min(pose_distance(view.corners, corners) for view in views for corners in reference)
    within = min(pose_distance(a.corners, b.corners) for a, b in combinations(views, 2))
    report["min_corner_registration_rms_to_fit_px"] = to_fit
    report["min_corner_registration_rms_within_holdout_px"] = within
    if min(to_fit, within) < LIMITS["holdout_min_view_separation_px"]:
        report["failed_gates"].append("Holdout contains a near-duplicate view")
    return report
