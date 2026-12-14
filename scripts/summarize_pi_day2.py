#!/usr/bin/env python3
"""Summarize Day 2 workload exit codes and locally recorded rates."""

import argparse
import csv
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    run = args.run

    def load(path: Path) -> dict:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    with ((run / "commands.csv").open(encoding="utf-8", newline="") as commands,
          (run / "matrix.csv").open("w", encoding="utf-8", newline="") as matrix):
        fields = ("profile", "workload", "exit_code", "acceptance", "capture_fps", "steady_processed_fps",
                  "gpu_renderer", "encoded_frames", "encode_frames_per_s", "imu_hz", "camera_queue_drops",
                  "wall_s", "peak_python_rss_kib", "target_bps")
        writer = csv.DictWriter(matrix, fieldnames=fields)
        writer.writeheader()
        for row in csv.DictReader(commands):
            workload = row["workload"]
            stage = run / row["profile"] / workload
            if workload == "synthetic-eval":
                stage = run / row["profile"] / "synthetic"
            evidence_name = {
                "synthetic-eval": "embedded_acceptance.json", "equivalence": "equivalence.json",
                "marker": "marker.json",
            }.get(workload, "report.json")
            report = load(stage / evidence_name)
            status = report.get("acceptance", "PASS" if row["exit_code"] == "0" else "FAIL")
            output = report.get("output") or {}
            camera = report.get("camera") or {}
            imu = report.get("imu") or {}
            encoded = output.get("h264") or {}
            runtime = report.get("metrics") or {}
            writer.writerow(row | {
                "acceptance": status, "capture_fps": camera.get("fps_or_hz"),
                "steady_processed_fps": (output.get("steady_completion_intervals") or {}).get("fps_or_hz"),
                "gpu_renderer": output.get("renderer") or report.get("renderer"),
                "encoded_frames": encoded.get("decoded_frames"), "encode_frames_per_s": ((encoded.get("completion_observations") or {}).get("steady_encoded_fps_estimate")
                                      or encoded.get("frames_per_processing_plus_drain_s")),
                "imu_hz": imu.get("fps_or_hz"), "camera_queue_drops": camera.get("queue_drops"),
                "wall_s": runtime.get("wall_s"), "peak_python_rss_kib": runtime.get("peak_python_rss_kib"),
                "target_bps": report.get("config", {}).get("encode", {}).get("bitrate_bps"),
            })


if __name__ == "__main__":
    main()
