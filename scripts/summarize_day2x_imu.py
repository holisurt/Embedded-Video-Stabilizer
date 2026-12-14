"""Summarize captured MPU-6050 observations and startup bias windows."""
import csv
import json
from pathlib import Path
from argparse import ArgumentParser

import numpy as np

def load(path):
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    timestamps = np.array([int(row["ready_ns"]) for row in rows], dtype=np.int64)
    gyro = np.array([[float(row["g"+axis+"_rad_s"]) for axis in "xyz"] for row in rows])
    temperature = np.array([int(row["temperature_raw"]) for row in rows])/340+36.53
    reading = np.array([int(row["read_complete_ns"])-int(row["read_start_ns"]) for row in rows])/1e6
    ids = np.array([int(row["sample_id"]) for row in rows])
    return timestamps, gyro, temperature, reading, ids

def summarize(timestamps, gyro, temperature, reading, ids):
    dt = np.diff(timestamps)/1e6
    return {
        "count": len(timestamps), "start_id": int(ids[0]), "end_id": int(ids[-1]),
        "mean_rad_s": gyro.mean(axis=0).tolist(), "std_rad_s": gyro.std(axis=0).tolist(),
        "mad_rad_s": (np.median(np.abs(gyro-np.median(gyro,axis=0)),axis=0)*1.4826).tolist(),
        "temperature_mean_c": float(temperature.mean()),
        "temperature_range_c": [float(temperature.min()), float(temperature.max())],
        "rate_hz": float(1000/dt.mean()), "interval_std_ms": float(dt.std()),
        "interval_p95_ms": float(np.percentile(dt,95)), "interval_max_ms": float(dt.max()),
        "nonmonotonic": int((dt<=0).sum()), "gaps_over_10ms": int((dt>10).sum()),
        "burst_read_p95_ms": float(np.percentile(reading,95)),
        "id_discontinuities": int((np.diff(ids) != 1).sum()),
    }


parser = ArgumentParser(description=__doc__)
parser.add_argument("run_root", type=Path)
parser.add_argument("--rejected", type=Path, default=Path("outputs/day2/pi-540p-imu-rejected.csv"))
arguments = parser.parse_args()
root = arguments.run_root
old_retry = load(root/"original-pi/outputs/imu540-retest/imu.csv")
old_meta = json.loads((root/"original-pi/outputs/imu540-retest/report.json").read_text())["imu"]["bias_estimate"]
old_window = (old_retry[4] >= old_meta["first_sample_id"]) & (old_retry[4] <= old_meta["last_sample_id"])
old_fail = load(arguments.rejected)
windows={}
for directory in sorted((root/"imu").glob("window-*")):
    data=load(directory/"imu.csv")
    bias=json.loads((directory/"report.json").read_text())["imu"]["bias_estimate"]
    mask=(data[4]>=bias["first_sample_id"]) & (data[4]<=bias["last_sample_id"])
    windows[directory.name]=summarize(*(x[mask] for x in data))
drift_dir=root/"imu/drift-600"
drift=load(drift_dir/"imu.csv")
d_report=json.loads((drift_dir/"report.json").read_text())
start,end=d_report["host_observation_window_ns"]
active_mask=(drift[0]>=start) & (drift[0]<=end)
active=tuple(a[active_mask] for a in drift)
minute_ids=(active[0]-active[0][0])//60_000_000_000
minutes=[summarize(*(a[minute_ids==m] for a in active)) for m in np.unique(minute_ids)
         if np.count_nonzero(minute_ids==m)>10]
bounds=np.array([x["mean_rad_s"] for x in minutes])
repeat=np.array([x["mean_rad_s"] for x in windows.values()])

summary = {
    "original_rejected_approximate_last_200": summarize(*(a[-200:] for a in old_fail)),
    "original_retry": summarize(*(x[old_window] for x in old_retry)),
    "repeatability": windows, "repeatability_peak_to_peak_bias_rad_s": np.ptp(repeat,axis=0).tolist(),
    "drift_active": summarize(*active), "drift_per_minute": minutes,
    "drift_first_to_last_minute_rad_s": (bounds[-1]-bounds[0]).tolist(),
    "drift_peak_to_peak_minute_means_rad_s": np.ptp(bounds,axis=0).tolist(),
    "accepted_run": d_report["acceptance"],
}
(root/"imu/analysis.json").write_text(json.dumps(summary,indent=2)+"\n")
print(json.dumps({k:v for k,v in summary.items() if k not in {"drift_per_minute","repeatability"}},indent=2))
