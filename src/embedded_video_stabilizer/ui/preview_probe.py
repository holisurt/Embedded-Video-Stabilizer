"""Operator-only standalone HDMI transport check, without sensors or GPU."""

import argparse
from pathlib import Path
from time import monotonic, sleep

import cv2
import numpy as np

from embedded_video_stabilizer import day3
from embedded_video_stabilizer.recording import write_json
from embedded_video_stabilizer.ui import ProcessedPreview, paint_label

SIZE = (960, 270)
FPS = 30
FRAMES = 150


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        day3.require_pi()
        day3.require_ready("HDMI transport diagnostic", "Five seconds.",
                           "Observe the paired labels and moving marker. No camera or IMU is used.")

        def action(target: Path) -> dict:
            preview = ProcessedPreview(target / "preview.log", SIZE, FPS)
            try:
                with preview:
                    frame = np.empty((SIZE[1], SIZE[0], 4), dtype=np.uint8)
                    deadline = monotonic()
                    for i in range(FRAMES):
                        frame[:] = (35, 20, 10, 255)
                        for base, label in ((0, "RAW — TEST PATTERN"), (480, "STABILIZED — TEST PATTERN")):
                            x = base+20+i*3 % 440
                            cv2.circle(frame, (x, 135), 14, (30, 210, 230, 255), -1)
                            paint_label(frame[:, base:base+480], label)
                        sleep(max(0, deadline-monotonic()))
                        preview.submit(frame)
                        deadline += 1/FPS
            finally:
                report = preview.report()
                write_json(target / "preview.json", report)
            ok = (report["complete_accounting"] and not report["pipe_failed"]
                  and report["fully_written"] >= .9*FRAMES and report["offered"] == FRAMES)
            return {"acceptance": "PASS" if ok else "FAIL", "preview": report}

        status = day3.run_experiment(args.output, "native-preview-probe", action, inputs={"operator_ready": True})
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    except (day3.Blocked, OSError, RuntimeError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
