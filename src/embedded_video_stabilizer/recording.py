"""Day 1 dataset I/O and explicitly software-encoded constant-rate MP4."""

from contextlib import contextmanager
import csv
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from typing import Iterable, Iterator

import cv2
import numpy as np
from numpy.typing import NDArray

from embedded_video_stabilizer.calibration import Calibration, load_calibration
from embedded_video_stabilizer.imu import IMU_GAP_NS, GyroSample, GyroSeries
from embedded_video_stabilizer.sync import (
    ClockAlignment, ClockDomain, DataStatus, FrameTimestamp, TimestampQuality, frame_times, integer,
)

SOFTWARE_ENCODER = "OpenCV FFmpeg mp4v (MPEG-4 Part 2, software)"


def profile_git_state() -> dict:
    def git(*args: str) -> str:
        result = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""
    revision = git("rev-parse", "HEAD")
    if revision:
        status = git("status", "--porcelain", "--untracked-files=normal")
        return {"revision": revision, "working_tree_dirty": bool(status)}
    manifest = Path("outputs/source-revision.txt")
    if manifest.is_file():
        deployed = manifest.read_text(encoding="utf-8").strip()
        if len(deployed) == 40 and all(char in "0123456789abcdef" for char in deployed):
            return {"revision": deployed, "working_tree_dirty": None, "source": "deployed_git_archive"}
    return {"revision": None, "working_tree_dirty": None}


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def rows(path: Path) -> Iterator[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames is None or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"Missing or duplicate CSV headers in {path.name}")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"Wrong column count in {path.name} line {reader.line_num}")
            yield row


def write_rows(path: Path, header: Iterable[str], data: Iterable[Iterable[object]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(data)


def parse_clock(record: dict) -> ClockDomain:
    return ClockDomain(record["name"], record["scale"], record["epoch"], record["reference_ns"],
                       record["event"], TimestampQuality(record["quality"]))


def frame_pts_ns(frame_id: int, fps: int) -> int:
    """Round the CFR container presentation coordinate using integer arithmetic."""
    return (frame_id * 1_000_000_000 + fps // 2) // fps


@contextmanager
def staged_directory(target: Path) -> Iterator[Path]:
    """Publish a complete new result directory after all its writers close."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Choose a fresh output directory: {target}")
    with TemporaryDirectory(prefix=".evs-", dir=target.parent) as temporary:
        stage = Path(temporary) / "result"
        stage.mkdir()
        yield stage
        stage.rename(target)


@contextmanager
def software_writer(path: Path, fps: int, size: tuple[int, int]) -> Iterator[cv2.VideoWriter]:
    if any(d % 2 for d in size):
        raise ValueError("The software MP4 writer requires even frame dimensions")
    writer = cv2.VideoWriter(path.as_posix(), cv2.CAP_FFMPEG,
                             cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    try:
        if not writer.isOpened():
            raise OSError(f"Could not open software MP4 writer: {path}")
        yield writer
    finally:
        writer.release()


def decode_video(
    path: Path, fps: int, size: tuple[int, int]
) -> Iterator[NDArray[np.uint8]]:
    capture = cv2.VideoCapture(path.as_posix(), cv2.CAP_FFMPEG)
    try:
        if not capture.isOpened():
            raise OSError(f"Could not open video: {path}")
        if not np.isclose(capture.get(cv2.CAP_PROP_FPS), fps, rtol=0, atol=0.01):
            raise ValueError(f"Container FPS differs from the declared profile in {path.name}")
        frame_id = 0
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            if frame.shape != (size[1], size[0], 3) or frame.dtype != np.uint8:
                raise ValueError(f"Decoded size or format differs from the profile in {path.name}")
            expected_ms = frame_pts_ns(frame_id, fps) / 1e6
            if not np.isclose(capture.get(cv2.CAP_PROP_POS_MSEC), expected_ms, rtol=0, atol=0.001):
                raise ValueError(f"Decoded container PTS differs from CFR mapping in {path.name}")
            frame_id += 1
            yield frame
    finally:
        capture.release()


@dataclass(frozen=True)
class ReplayDataset:
    metadata: dict
    calibration: Calibration
    frame_timestamps_ns: tuple[int, ...]
    gyro: GyroSeries
    alignment: ClockAlignment
    max_frame_gap_ns: int


def load_replay(dataset: Path, config: dict, *, allow_distorted: bool = False) -> ReplayDataset:
    metadata = read_json(dataset / "metadata.json")
    status = metadata.get("status")
    camera = config["camera"]
    width, height, fps = camera["width"], camera["height"], camera["target_fps"]
    if config["runtime"]["mode"] not in ("offline", "synthetic"):
        raise ValueError("Offline processing requires a host profile")
    if (type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1
            or status not in ("synthetic", "measured")):
        raise ValueError("Replay requires a supported schema and synthetic or measured provenance")
    if config["runtime"]["mode"] == "synthetic" and status != "synthetic":
        raise ValueError("The synthetic profile requires a synthetic dataset")
    provenance = metadata.get("clock_alignment_provenance")
    if metadata.get("same_motion") is not True or not isinstance(provenance, str) or not provenance.strip():
        raise ValueError("Replay requires a documented same-motion clock alignment")
    if (metadata["image_size_px"] != [width, height] or integer(metadata["fps"], "Dataset FPS") != fps
            or integer(metadata["declared_lost_frames"], "Declared frame loss") != 0
            or integer(metadata["declared_lost_samples"], "Declared sample loss") != 0):
        raise ValueError("Replay requires matching dimensions and rate and zero declared losses")
    cal = load_calibration(dataset / "calibration.json", width=width, height=height, status=status)
    if not allow_distorted:
        cal.require_rectified()
    if metadata["session_id"] != cal.provenance.session_id:
        raise ValueError("Calibration and replay session provenance differ")
    imu_clock, cam_clock = parse_clock(metadata["imu_clock"]), parse_clock(metadata["camera_clock"])
    if (imu_clock.scale == "synthetic") != (status == "synthetic"):
        raise ValueError("Replay provenance and clock type differ")
    alignment = ClockAlignment(imu_clock, cam_clock, cal.imu_to_camera_offset_ns)
    records = []
    for row in rows(dataset / "frames.csv"):
        fid = int(row["frame_id"])
        if row["sensor_clock"] != cam_clock.name or int(row["container_pts_ns"]) != frame_pts_ns(fid, fps):
            raise ValueError("Frame clock or CFR presentation mapping does not match metadata")
        records.append(FrameTimestamp(fid, int(row["sensor_timestamp_ns"]),
                                      float(row["exposure_us"]), DataStatus(row["status"])))
    frame_gap = integer(metadata["max_frame_gap_ns"], "Maximum frame gap (ns)")
    timestamps = frame_times(records, max_gap_ns=frame_gap)
    if len(timestamps) != integer(metadata["frame_count"], "Expected frame count"):
        raise ValueError("Frame metadata count mismatch")
    gyro_samples = []
    for row in rows(dataset / "imu.csv"):
        if row["sensor_clock"] != imu_clock.name or row["timestamp_quality"] != imu_clock.quality:
            raise ValueError("Gyro timestamp quality or clock does not match metadata")
        omega = tuple(float(row[f"g{axis}_rad_s"]) for axis in "xyz")
        gyro_samples.append(GyroSample(int(row["sample_id"]), int(row["timestamp_ns"]),
                                       omega, DataStatus(row["status"])))
    imu_gap = integer(metadata["max_imu_gap_ns"], "Maximum gyro gap (ns)")
    if status == "measured":
        # A measured recording cannot authorize integration across a missing nominal observation.
        imu_gap = min(imu_gap, IMU_GAP_NS-1)
    gyro = GyroSeries(imu_clock, tuple(gyro_samples), imu_gap)
    return ReplayDataset(metadata, cal, timestamps, gyro, alignment, frame_gap)
