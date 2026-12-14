#!/usr/bin/env python3
"""Pack only requested Day 2++ logs and sensor metadata, with a checksum manifest."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
NAMES = {
    "camera.csv", "commands.csv", "console.log", "distributions.json", "failure.json", "gap-events.csv",
    "gc-windows.csv", "imu.csv", "imu-windows.csv", "report.json", "reliability.json",
    "camera-windows.csv", "pipeline_frames.csv", "pipeline-windows.csv", "encoder-progress-windows.csv",
    "stabilized.encoder-progress.csv", "stabilized.ffmpeg.log", "summary.json", "timed-gap-events.csv",
    "timing_gc.csv", "timing_imu_gc.csv", "watchdog.csv", "watchdog-windows.csv", "equivalence.json",
    "poll-host-counters.csv", "host-counter-windows.csv",
    "marker.json", "metrics.json", "embedded_acceptance.json", "d2xx-schedstats.txt", "source-revision.txt",
}
CREDENTIAL = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{20,}|github_pat_|\bAKIA[A-Z0-9]{16}")


def package(base: Path, target: Path):
    docs = ROOT / "reports/handoff/D2XX-CLOSE-001.md"
    groups = ("original", "matrix", "analysis", "preflight", "sustained")
    top_logs = ("deploy.log", "deploy-final.log", "deploy-batch.log", "deploy-retained.log", "host-final-smoke.log",
                "fault-hardening.log", "kernel-original.log", "validation-command.log", "sustain-command.log",
                "retained-regression.log", "host-counters-pi.log")
    records = [(p, f"Day 2++ {group} evidence") for group in groups for p in sorted((base / group).rglob("*"))
               if p.is_file() and (p.name in NAMES or (group == "matrix" and p.suffix == ".log"))]
    records.extend((base / name, "Verification transcript") for name in top_logs if (base / name).is_file())
    records.append((docs, "English engineering handoff"))
    state = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip()
    if not all((base / group).is_dir() for group in groups):
        raise ValueError("Missing required evidence group")
    manifest = {"repository_head": state, "baseline": "1047cefd9fc1e7d3cf2fc550a262f61da807c9e5",
                "members": [], "exclusions": ["Video and still frames", "Credentials and unrelated network/system logs",
                "Complete original raw CSV, retained locally; event windows are bundled"]}
    with tarfile.open(target, "x:gz") as archive:
        def add(name, data):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            archive.addfile(entry, BytesIO(data))
        for path, provenance in records:
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT) or path.stat().st_size > 70_000_000:
                raise ValueError(f"Unexpected evidence size or path: {path}")
            sanitized = path.read_text().replace(str(ROOT), "<HOST_WORKSPACE>")
            if CREDENTIAL.search(sanitized):
                raise ValueError(f"Credential-like material in {path}")
            sanitized = re.sub(r"/home/[^/\s'\";]+", "<HOME>", sanitized)
            sanitized = re.sub(r"\b[\w.-]+@raspberrypi\.local\b", "<CONFIRMED_PI_ENDPOINT>", sanitized)
            payload = sanitized.encode()
            name = path.relative_to(ROOT).as_posix()
            add(name, payload)
            manifest["members"].append({"path": name, "sha256": sha256(payload).hexdigest(), "origin": provenance})
        add("MANIFEST.json", json.dumps(manifest, indent=2).encode()+b"\n")
    print(f"{target.resolve()} ({len(records)} evidence files)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence_root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package(args.evidence_root.resolve(), args.output)
