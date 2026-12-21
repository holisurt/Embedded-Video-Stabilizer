#!/usr/bin/env python3
"""Reconcile an encoded XYZ jump with the optional original sender bundle."""

import argparse
from bisect import bisect_left
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess

import cv2
import numpy as np

from compare_runtime import decoder_command, FRAME_BYTES, HEIGHT, rows, WIDTH
from scripts.experimental_xyz import visible_ids

IMU_GAP_NS = 10_000_000
PATTERN = (9, 6)
WARP_KEYS = tuple(f"h{i}{j}" for i in range(3) for j in range(3))


def sha256(path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


def probe(video):
    result = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-show_frames",
        "-show_entries", "stream=width,height,time_base,avg_frame_rate:frame=best_effort_timestamp,pict_type",
        "-of", "json", str(video),
    ]))
    stream = result["streams"][0]
    if (stream["width"], stream["height"]) != (2*WIDTH, HEIGHT):
        raise ValueError("Expected a paired 1920×540 video")
    return stream, result["frames"]


def board(panel):
    gray = cv2.cvtColor(panel, cv2.COLOR_BGRA2GRAY)
    found, corners = cv2.findChessboardCornersSB(gray, PATTERN)
    if not found:
        return None
    corners = corners.reshape(-1, 2).astype(np.float64)
    # The unmarked grid has a 180° ambiguity. Use image-right along the rows.
    if corners[PATTERN[0]-1, 0] < corners[0, 0]:
        corners = corners[::-1]
    return corners


def apply(matrix, points):
    homog = np.c_[points, np.ones(len(points))] @ matrix.T
    return homog[:, :2] / homog[:, 2:]


def angle_deg(matrix):
    # atan2 retains precision at small angles.
    axis = np.array([matrix[2, 1]-matrix[1, 2], matrix[0, 2]-matrix[2, 0], matrix[1, 0]-matrix[0, 1]])
    return math.degrees(math.atan2(np.linalg.norm(axis), np.trace(matrix)-1))


def features(pixel_matrix, left, right):
    inverse = np.linalg.inv(pixel_matrix)
    rays = []
    for points in (left, right):
        ray = np.c_[points, np.ones(len(points))] @ inverse.T
        rays.append(ray / np.linalg.norm(ray, axis=1, keepdims=True))
    u, _, vh = np.linalg.svd(rays[1].T @ rays[0])
    correction = u @ np.diag([1, 1, np.linalg.det(u @ vh)]) @ vh
    estimated = apply(pixel_matrix @ correction @ inverse, left)
    residual = np.linalg.norm(estimated-right, axis=1)
    return correction, float(np.sqrt(np.mean(residual**2)))


def quaternion_step_deg(previous, current, keys):
    old, new = (np.array([float(row[k]) for k in keys]) for row in (previous, current))
    dot = abs(float(old @ new)) / (np.linalg.norm(old)*np.linalg.norm(new))
    return math.degrees(2*math.acos(min(1.0, dot)))


def write_csv(path, records):
    fields = list(dict.fromkeys(key for entry in records for key in entry))
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fields)
        writer.writeheader()
        writer.writerows(records)


def read_sender(directory, receiver, out, offset):
    receiver_digest = sha256(receiver)
    if sha256(directory / "sent.ts") != receiver_digest:
        raise ValueError("Sender and receiver TS checksums differ")
    decisions = rows(directory / "frames.csv")
    camera = rows(directory / "camera.csv")
    by_output = {int(r["output_index"]): r for r in decisions if r["output_index"]}
    by_id = {int(r["frame_id"]): r for r in camera}
    imu = []
    section = -1
    for row in rows(directory / "imu.csv"):
        if row["status"] == "drop_newest":
            continue
        current = int(row["ready_ns"]) + offset
        previous = imu[-1] if imu else None
        clipped = any(int(row.get(k, 0)) in (-32768, 32767) for k in ("gx_raw", "gy_raw", "gz_raw"))
        valid = row["status"] == "queued" and not clipped
        spacing = current-int(previous["mapped_camera_ns"]) if previous else None
        missing = int(row["sample_id"])-int(previous["sample_id"])-1 if previous else 0
        split = bool(previous and (spacing >= IMU_GAP_NS or missing or not valid or not previous["valid"]))
        if valid and (not previous or split):
            section += 1
        imu.append({**row, "mapped_camera_ns": current, "interval_ns": spacing, "missing_ids": missing,
                    "valid": valid, "discontinuity": split, "section": section})
    if len(by_output) != len([r for r in decisions if r["output_index"]]) or len(by_id) != len(camera):
        raise ValueError("Duplicate encoder output index or camera source ID")
    (out / "sender-sha256.txt").write_text(f"{receiver_digest}  sent.ts and {receiver}\n")
    return by_output, by_id, imu


def additional_crop(sender: Path | None) -> np.ndarray:
    settings = sender / "settings.txt" if sender else None
    if settings and settings.is_file():
        for line in settings.read_text().splitlines():
            if line.startswith("paired_crop="):
                x, y, width, height = map(int, line.split("=", 1)[1].split(","))
                sx, sy = WIDTH/width, HEIGHT/height
                return np.array([[sx, 0, sx*(0.5-x)-0.5],
                                 [0, sy, sy*(0.5-y)-0.5], [0, 0, 1]])
    return np.eye(3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--intrinsics", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--sender", type=Path)
    parser.add_argument("--after", type=int, nargs="+", required=True, help="Zero-based decoded indices after jumps")
    parser.add_argument("--radius", type=int, default=15)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.radius < 15 or any(index < 1 for index in args.after):
        parser.error("Radius must be at least 15 and indices must be positive")

    cv2.setNumThreads(2)
    profile = json.loads(args.profile.read_text())
    intrinsics = np.array(json.loads(args.intrinsics.read_text())["K"])
    zoom = profile["zoom"]
    crop = np.array([[zoom, 0, (1-zoom)*(WIDTH-1)/2],
                     [0, zoom, (1-zoom)*(HEIGHT-1)/2], [0, 0, 1]])
    pixel_matrix = additional_crop(args.sender) @ crop @ intrinsics
    inverse_pixel_matrix = np.linalg.inv(pixel_matrix)
    stream, frames = probe(args.video)
    wanted = {i for event in args.after for i in range(max(0, event-1-args.radius), min(len(frames), event+args.radius+1))}
    if max(args.after) >= len(frames):
        raise ValueError("Requested frame index is past the end of the video")
    args.out.mkdir()
    sender = read_sender(args.sender, args.video, args.out, profile["offset_ns"]) if args.sender else None
    if sender and len(sender[0]) != len(frames):
        raise ValueError("Sender decision count differs from probed frame count")
    imu_times = [row["mapped_camera_ns"] for row in sender[2]] if sender else []
    ledger, measured = [], {}
    t0 = int(frames[0]["best_effort_timestamp"])
    num, den = map(int, stream["time_base"].split("/"))

    with subprocess.Popen(decoder_command(args.video), stdout=subprocess.PIPE) as decoder:
        for i, meta in enumerate(frames):
            payload = decoder.stdout.read(FRAME_BYTES*2)
            if len(payload) != FRAME_BYTES*2:
                raise ValueError(f"Truncated decoder output at index {i}")
            image = np.frombuffer(payload, dtype=np.uint8).reshape(HEIGHT, WIDTH*2, 4)
            raw_id, stab_id = visible_ids(image)
            if raw_id != stab_id:
                raise ValueError(f"Panel IDs differ at decoded index {i}")
            pts = int(meta["best_effort_timestamp"])
            row = {"index": i, "raw_id": raw_id, "stabilized_id": stab_id, "pts": pts,
                   "elapsed_s": (pts-t0)*num/den, "pict_type": meta["pict_type"]}
            if ledger:
                row["pts_step"] = pts - ledger[-1]["pts"]
            if sender:
                decision = sender[0][i]
                identity = int(decision["frame_id"])
                camera = sender[1][identity]
                sensor = int(decision["sensor_ns"])
                if identity % 4096 != raw_id or sensor != int(camera["sensor_ns"]):
                    raise ValueError(f"Sender lineage differs at decoded index {i}")
                row.update(decision)
                row["camera_sequence"] = camera["sequence"]
                row["camera_step_ns"] = sensor - int(ledger[-1]["sensor_ns"]) if ledger else None
                row["queue_wait_ns"] = int(decision["render_start_ns"])-int(decision["ready_ns"])
                forward = np.array([float(decision[k]) for k in WARP_KEYS]).reshape(3, 3)
                logged = inverse_pixel_matrix @ forward @ intrinsics
                row["logged_correction_deg"] = angle_deg(logged)
                if ledger:
                    previous = ledger[-1]
                    for label, keys in (("measured", ("qw", "qx", "qy", "qz")),
                                        ("smoothed", ("sw", "sx", "sy", "sz"))):
                        row[f"{label}_pose_step_deg"] = quaternion_step_deg(previous, row, keys)
                    old_forward = np.array([float(previous[k]) for k in WARP_KEYS]).reshape(3, 3)
                    old_correction = inverse_pixel_matrix @ old_forward @ intrinsics
                    row["logged_correction_step_deg"] = angle_deg(logged @ old_correction.T)
                bracket = bisect_left(imu_times, sensor)
                for name, position in (("imu_left", bracket-1), ("imu_right", bracket)):
                    if 0 <= position < len(imu_times):
                        sample = sender[2][position]
                        for k in ("sample_id", "section", "mapped_camera_ns", "interval_ns", "valid"):
                            row[f"{name}_{k}"] = sample[k]
            ledger.append(row)
            if i not in wanted:
                continue
            left, right = board(image[:, :WIDTH]), board(image[:, WIDTH:])
            if left is not None and right is not None:
                correction, residual = features(pixel_matrix, left, right)
                measured[i] = (left, right, correction)
                row["correction_deg"] = angle_deg(correction)
                row["fit_rms_px"] = residual
                for name, points in (("raw", left), ("stabilized", right)):
                    x, y = points.mean(axis=0)
                    edge = points[PATTERN[0]-1]-points[0]
                    row[f"{name}_center_x"] = x
                    row[f"{name}_center_y"] = y
                    row[f"{name}_edge_deg"] = math.degrees(math.atan2(edge[1], edge[0]))
            if i in args.after or i+1 in args.after:
                if not cv2.imwrite(str(args.out / f"frame-{i:04}.png"), image):
                    raise OSError(f"Could not write diagnostic frame {i}")
        if decoder.stdout.read(1) or decoder.wait():
            raise ValueError("Decoder and FFprobe frame counts differ")
    jumps = []
    for i in sorted(wanted):
        if i-1 not in measured or i not in measured:
            continue
        old_left, old_right, old_fix = measured[i-1]
        left, right, fix = measured[i]
        row = ledger[i]
        row["correction_step_deg"] = angle_deg(fix @ old_fix.T)
        for name, old, current in (("raw", old_left, left), ("stabilized", old_right, right)):
            row[f"{name}_center_step_px"] = np.linalg.norm((current-old).mean(axis=0))
            old_edge = old[PATTERN[0]-1]-old[0]
            new_edge = current[PATTERN[0]-1]-current[0]
            row[f"{name}_edge_step_deg"] = abs(math.degrees(math.atan2(
                old_edge[0]*new_edge[1]-old_edge[1]*new_edge[0], old_edge @ new_edge)))
    for i in args.after:
        jumps.append({"before": ledger[i-1], "after": ledger[i]})
        low = max(0, i-1-args.radius)
        high = min(len(ledger), i+args.radius+1)
        write_csv(args.out / f"window-{i:04}.csv", ledger[low:high])
        if sender:
            lo = int(ledger[low]["sensor_ns"])-30_000_000
            hi = int(ledger[high-1]["sensor_ns"])+30_000_000
            write_csv(args.out / f"imu-{i:04}.csv", [r for r in sender[2] if lo <= r["mapped_camera_ns"] <= hi])
    write_csv(args.out / "decoded-lineage.csv", ledger)
    summary = {"receiver_sha256": sha256(args.video), "sender_verified": bool(sender),
               "time_base": stream["time_base"], "fps": stream["avg_frame_rate"], "decoded_frames": len(ledger),
               "unique_pts_steps": sorted({row["pts_step"] for row in ledger[1:]}),
               "ids_equal_indices": all(row["raw_id"] == row["index"] for row in ledger),
               "board_tracked": len(measured), "requested_window_frames": len(wanted), "jumps": jumps}
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n")


if __name__ == "__main__":
    main()
