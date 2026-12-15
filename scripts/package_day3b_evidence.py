"""Copy allowlisted metrics from sealed Phase B replays into a new shareable directory."""

import argparse
from pathlib import Path
from shutil import copyfile

from embedded_video_stabilizer.day3 import evidence_manifest
from embedded_video_stabilizer.recording import read_json, staged_directory

FILES = ("experiment.json", "metrics.json", "frames.csv", "imu-gaps.csv")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("runs", type=Path, nargs="+")
    args = parser.parse_args()
    output = args.output.resolve()
    names = {run.name for run in args.runs}
    if len(names) != len(args.runs) or any(output.is_relative_to(run.resolve()) for run in args.runs):
        parser.error("Use distinct run names and an output directory outside all input runs")
    for run in args.runs:
        if (run / "SHA256SUMS").read_text(encoding="utf-8") != evidence_manifest(run):
            parser.error(f"Replay evidence failed SHA-256 verification: {run}")
        if read_json(run / "experiment.json")["experiment_id"] not in ("D3B-B02", "D3B-B03"):
            parser.error(f"Expected Phase B replay evidence: {run}")
    with staged_directory(args.output) as stage:
        for run in args.runs:
            target = stage / run.name
            target.mkdir()
            for name in FILES:
                copyfile(run / name, target / name)
            geometry = run / "geometry/equivalence.json"
            if geometry.is_file():
                copyfile(geometry, target / "geometry-equivalence.json")
        (stage / "SHA256SUMS").write_text(evidence_manifest(stage), encoding="utf-8")
    print(f"PASS Packaged replay metrics at {args.output}", flush=True)


if __name__ == "__main__":
    main()
