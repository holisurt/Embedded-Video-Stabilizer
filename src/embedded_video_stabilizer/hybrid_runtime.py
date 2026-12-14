"""Frame consumers and shared benchmark accounting for Day 2 modes."""

from contextlib import ExitStack
import csv
from pathlib import Path
from time import perf_counter_ns

import cv2
import numpy as np

from embedded_video_stabilizer.capture import boottime_ns
from embedded_video_stabilizer.encode import HardwareEncoder, verify_video
from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.recording import frame_pts_ns, rows
from embedded_video_stabilizer.stab.warp import WarpRequest, warp_cpu
from embedded_video_stabilizer.telemetry import intervals, percentiles_ns
from embedded_video_stabilizer.ui import ProcessedPreview, paint_label

FRAME_FIELDS = (
    "frame_id", "sensor_timestamp_ns", "output_index", "container_pts_ns", "phase", "queue_wait_ns",
    "decode_ns", "input_conversion_ns", "warp_ns", "upload_submit_ns", "draw_submit_ns", "readback_ns", "conversion_ns",
    "submission_ns", "after_processing_ns", "host_transport_ns", "invalid_fraction",
    "warp_bridge_ns", "pose_request_ns", "previous_ledger_write_ns",
)


class FrameConsumer:
    """Synchronous warp/encode chain. No unbounded in-process downstream queues."""

    def __init__(
        self, target: Path, config: dict, *, library: Path | None, backend: str, hardware_encode: bool,
        preview: bool = False, require_v3d: bool = True,
    ) -> None:
        camera = config["camera"]
        self.size = (camera["width"], camera["height"])
        self.fps = camera["target_fps"]
        self.target = target
        self.backend = backend
        self.library = library
        self.require_v3d = require_v3d
        self.encoder = HardwareEncoder(target / "stabilized.mp4", self.size, fps=self.fps,
                                       bitrate=config["encode"]["bitrate_bps"]) if hardware_encode else None
        self.preview = ProcessedPreview(target / "preview.log", self.size, self.fps) if preview else None
        self.gpu = None
        self.renderer: str | None = None
        self.graphics_info: str | None = None
        self.processed = 0
        self.first_emit_ns: int | None = None
        self.closed_ns: int | None = None
        self.last_frame_id: int | None = None
        self.last_sensor_ns: int | None = None
        self.metadata_io_ns = 0
        self.previous_ledger_write_ns = None

    def __enter__(self) -> "FrameConsumer":
        with ExitStack() as stack:
            if self.encoder:
                stack.enter_context(self.encoder)
            if self.preview:
                stack.enter_context(self.preview)
            if self.backend == "egl_gles":
                if self.library is None:
                    raise ValueError("A native library path is required")
                self.gpu = stack.enter_context(NativeWarp(self.library, self.size, require_v3d=self.require_v3d))
                self.renderer = self.gpu.renderer
                self.graphics_info = self.gpu.graphics_info
            file = stack.enter_context((self.target / "pipeline_frames.csv").open("x", newline="", encoding="utf-8"))
            self._csv = csv.DictWriter(file, FRAME_FIELDS, restval="")
            self._csv.writeheader()
            self._stack = stack.pop_all()
        return self

    def emit(
        self, frame: np.ndarray, *, frame_id: int, sensor_ns: int, request: WarpRequest | None = None,
        observed_ns: int | None = None, label: str | None = None, measure_mask: bool = False,
        phase: str = "steady", decode_ns: int | None = None, input_conversion_ns: int | None = None,
        pose_request_ns: int | None = None,
    ) -> float | None:
        if (self.last_frame_id is not None and frame_id <= self.last_frame_id) or (
            self.last_sensor_ns is not None and sensor_ns <= self.last_sensor_ns
        ):
            raise ValueError("Frame IDs and sensor timestamps must increase")
        record = {"frame_id": frame_id, "sensor_timestamp_ns": sensor_ns,
                  "output_index": self.processed, "phase": phase}
        if self.encoder:
            record["container_pts_ns"] = frame_pts_ns(self.processed, self.fps)
        started = perf_counter_ns()
        if self.first_emit_ns is None:
            self.first_emit_ns = started
        if observed_ns is not None:
            record["queue_wait_ns"] = boottime_ns()-observed_ns
        invalid_fraction = None
        if self.gpu:
            if request is None:
                raise ValueError("A GPU frame requires its WarpRequest")
            begin_bridge = perf_counter_ns()
            output, timing = self.gpu.process(frame, request, frame_id=frame_id)
            record["warp_bridge_ns"] = (perf_counter_ns()-begin_bridge
                                        - timing.upload_submit_ns-timing.draw_submit_ns-timing.readback_ns)
            record.update(timing.as_dict())
            if measure_mask:
                invalid_fraction = 1 - np.count_nonzero(output[..., 3]) / output[..., 3].size
        elif self.backend == "cpu_reference":
            if request is None:
                raise ValueError("A CPU frame requires its WarpRequest")
            bgr = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            warped, mask = warp_cpu(bgr, request)
            output = cv2.cvtColor(warped, cv2.COLOR_BGR2BGRA)
            invalid_fraction = float((~mask).mean())
        else:
            output = frame
        record["warp_ns"] = perf_counter_ns() - started
        record.update(decode_ns=decode_ns, input_conversion_ns=input_conversion_ns, pose_request_ns=pose_request_ns)
        record["invalid_fraction"] = invalid_fraction
        if label and (self.encoder or self.preview):
            paint_label(output, label)
        if self.encoder:
            record["conversion_ns"], record["submission_ns"] = self.encoder.submit(output)
        if self.preview:
            self.preview.submit(output)
        processed_ns = boottime_ns()
        record["after_processing_ns"] = processed_ns
        if observed_ns is not None:
            record["host_transport_ns"] = processed_ns-observed_ns
        record["previous_ledger_write_ns"] = self.previous_ledger_write_ns
        metadata_start = perf_counter_ns()
        self._csv.writerow(record)
        self.previous_ledger_write_ns = perf_counter_ns()-metadata_start
        self.metadata_io_ns += self.previous_ledger_write_ns
        self.last_frame_id, self.last_sensor_ns = frame_id, sensor_ns
        self.processed += 1
        return invalid_fraction

    def __exit__(self, *exc) -> None:
        self._stack.__exit__(*exc)
        self.closed_ns = perf_counter_ns()

    def summary(self) -> dict:
        records = list(rows(self.target / "pipeline_frames.csv"))
        stage_names = ("queue_wait_ns", "decode_ns", "input_conversion_ns", "warp_ns", "upload_submit_ns", "draw_submit_ns",
                       "readback_ns", "conversion_ns", "submission_ns", "host_transport_ns",
                       "warp_bridge_ns", "pose_request_ns")
        stages = {stage: percentiles_ns(int(row[stage]) for row in records if row[stage])
                  for stage in stage_names}
        timing = intervals([int(row["after_processing_ns"]) for row in records], gap_ns=50_000_000)
        steady = intervals([int(row["after_processing_ns"]) for row in records if row["phase"] == "steady"],
                           gap_ns=50_000_000)
        encode = None
        if self.encoder and self.processed:
            info = verify_video(self.encoder.target, size=self.size, fps=self.fps, frames=self.processed)
            total_from_first_frame_s = (self.closed_ns-self.first_emit_ns)/1e9
            encode = {
                "device": "/dev/video11", "driver": "bcm2835-codec", "input": "I420 tightly packed",
                "i420_backend": self.encoder.converter.backend,
                "submitted_frames": self.encoder.submitted, "decoded_frames": self.processed,
                "drain_ns": self.encoder.drain_ns, "verified_stream": info,
                "completion_observations": self.encoder.completion_summary(),
                "frames_per_processing_plus_drain_s": (
                    self.processed/total_from_first_frame_s if total_from_first_frame_s else None
                ),
            }
        return {
            "renderer": self.renderer, "graphics_info": self.graphics_info, "processed_frames": self.processed,
            "frame_completion_intervals": timing, "steady_completion_intervals": steady,
            "drain_frames": sum(row["phase"] == "drain" for row in records), "stages": stages,
            "ledger_write_total_ns": self.metadata_io_ns, "h264": encode,
            "preview": None if not self.preview else {key: getattr(self.preview, key)
                                                     for key in ("submitted", "dropped", "failed")},
        }
