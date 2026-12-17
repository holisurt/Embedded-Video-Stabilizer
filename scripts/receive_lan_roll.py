"""Play the LAN H.264 preview with FFplay and record receiver-local decode metrics."""

import argparse
import csv
from itertools import pairwise
import json
from pathlib import Path
import re
import subprocess
from time import monotonic_ns

LISTEN = "udp://10.42.0.1:5600?localaddr=10.42.0.1&sources=10.42.0.2&fifo_size=512&timeout=10000000"
FRAME = re.compile(r"\bn:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:\s*([-+\deE.]+)")


def ffplay_command(address: str) -> list[str]:
    return [
        "ffplay", "-hide_banner", "-autoexit", "-nostats", "-loglevel", "info", "-an", "-f", "mpegts",
        "-probesize", "32768", "-analyzeduration", "100000", "-flags", "low_delay", "-threads", "1",
        "-noinfbuf", "-noframedrop", "-sync", "video", "-vf", "showinfo=checksum=0", "-window_title",
        "RAW / STABILIZED — LAN roll preview", address,
    ]


def summarize(frames: list[tuple[int, float, int]], returncode: int) -> dict:
    pts_steps = [b[1]-a[1] for a, b in pairwise(frames)]
    decode_steps = [b[2]-a[2] for a, b in pairwise(frames)]
    steady = decode_steps[15:-15]
    return {
        "decoded_to_filter_frames": len(frames),
        "arrival_clock": "Laptop CLOCK_MONOTONIC at FFplay showinfo observation",
        "fps_at_filter_observed": (len(decode_steps) * 1e9 / sum(decode_steps)
                                   if decode_steps and sum(decode_steps) else None),
        "steady_fps_at_filter_observed": len(steady) * 1e9 / sum(steady) if steady and sum(steady) else None,
        "steady_max_filter_observation_gap_ms": max(steady) / 1e6 if steady else None,
        "max_filter_observation_gap_ms": max(decode_steps, default=0) / 1e6 if decode_steps else None,
        "pts_gap_events": sum(step > 1.5 / 30 for step in pts_steps),
        "missing_30fps_pts_slots_inside_received_range": sum(max(0, round(step * 30) - 1) for step in pts_steps),
        "nonincreasing_pts_steps": sum(step <= 0 for step in pts_steps),
        "ffplay_returncode": returncode, "cross_host_latency_ns": None, "physical_display_latency_ns": None,
    }


def receive(target: Path, address: str = LISTEN) -> dict:
    target.mkdir(parents=True, exist_ok=False)
    frames = []
    with (target / "ffplay.log").open("x", encoding="utf-8") as log:
        with subprocess.Popen(ffplay_command(address), stderr=subprocess.PIPE, text=True,
                              encoding="utf-8", errors="replace") as player:
            try:
                for line in player.stderr:
                    observed = monotonic_ns()
                    log.write(line)
                    if "Parsed_showinfo_" in line and (match := FRAME.search(line)):
                        frames.append((int(match[1]), float(match[2]), observed))
            except KeyboardInterrupt:
                player.terminate()
            finally:
                if player.poll() is None:
                    try:
                        player.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        player.kill()
                        player.wait()
    with (target / "received-frames.csv").open("x", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("filter_frame_index", "pts_seconds", "observed_monotonic_ns"))
        writer.writerows(frames)
    metrics = summarize(frames, player.returncode)
    (target / "receiver-metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    return metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        metrics = receive(args.output)
    except OSError as error:
        print(f"FAIL {error}", flush=True)
        return 1
    print(json.dumps(metrics, indent=2), flush=True)
    return 0 if metrics["decoded_to_filter_frames"] and metrics["ffplay_returncode"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
