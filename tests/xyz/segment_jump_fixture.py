#!/usr/bin/env python3
"""Create an isolated IMU-gap control from the standard synthetic video fixture."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from compare_runtime import fixture, rows, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    profile = json.loads(args.profile.read_text())
    fixture(args.out, profile)
    camera = rows(args.out / "frames.csv")
    first = int(camera[0]["sensor_ns"])
    last = int(camera[-1]["sensor_ns"])
    gap = int(camera[90]["sensor_ns"])-20_000_000
    bias = np.asarray(json.loads((args.out / "capture.json").read_text())["bias"]["gyro_bias_rad_s"])
    rate = np.asarray(profile["R_CI"]).T @ np.array([0, 0, 0.25]) + bias
    mapped_times = range(first-15_000_000, last+30_000_000, 5_000_000)
    for name, times in (("control", mapped_times), ("gap", (t for t in mapped_times if t != gap))):
        with (args.out / f"imu-{name}.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(("sample_id", "ready_ns", "read_start_ns", "read_complete_ns",
                             "gx_rad_s", "gy_rad_s", "gz_rad_s", "status"))
            for i, mapped in enumerate(times):
                ready = mapped-profile["offset_ns"]
                writer.writerow((i, ready, ready+200, ready+4_000_000, *rate, "queued"))
    write_json(args.out / "experiment.json", {
        "fixture": "synthetic constant camera Z-axis rate plus one omitted 200 Hz sample",
        "sample_ids": "renumbered, leaving only the 10 ms timing gap as a trigger",
        "gap_mapped_camera_ns": gap, "frame_pair": [89, 90],
        "prediction": "both frames retain pose support but the independent clipped windows can jump",
    })


if __name__ == "__main__":
    main()
