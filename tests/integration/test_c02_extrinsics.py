"""Synthetic capture ledgers, projected corners and C02 fit/holdout seals."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.recording import frame_pts_ns, read_json, write_json, write_rows
from scripts import c01_model, day3c_extrinsics as c02
from scripts import day3c_intrinsics as c01
from tests.unit.test_c02_rotation import D, K, R_CI, fixture

CROP = "(688, 700, 1920, 1080)"
CONFIG = {"main": {"size": list(roll.SIZE), "format": "XRGB8888"},
          "sensor": {"bit_depth": 10, "output_size": [1920, 1080]}, "active_transform": c01.IDENTITY_TRANSFORM,
          "rotation_deg": 0, "requested_fps": 30, "pixel_byte_order": "BGRX"}
SIGNATURE = roll.stream_signature(0, CONFIG, CROP)
OFFSET = -7_000_000
SECONDS = 4
NATIVE_DIGEST = "a" * 64


def synthesize_take(path: Path, role: str, phase: float, c01_digest: str, epoch: int,
                    frozen: str | None = None) -> list[np.ndarray]:
    """Write sealed synthetic camera/IMU ledgers and supply projected detections separately."""
    frames = SECONDS * roll.FPS
    motion, times, rates = fixture(OFFSET, phase, epoch_ns=epoch, frames=frames)
    stamps = [motion.starts_ns[0], *motion.ends_ns]
    bias = np.array([.011, -.009, .013])
    prefix = np.arange(times[0]-1_100_000_000, times[0], 5_000_000)
    imu_ns = np.concatenate((prefix, times))
    biased_rates = np.concatenate((np.zeros((len(prefix), 3)), rates)) + bias
    write_rows(path / "frames.csv", roll.CAM_HEADER,
               ((i, i+57, stamp, 4000, stamp+200_000, frame_pts_ns(i, roll.FPS), "queued", CROP)
                for i, stamp in enumerate(stamps)))
    write_rows(path / "imu.csv",
               ("sample_id", "ready_ns", "read_start_ns", "read_complete_ns",
                "gx_rad_s", "gy_rad_s", "gz_rad_s", "status"),
               ((i, stamp, stamp+1000, stamp+2000, *w, "queued")
                for i, (stamp, w) in enumerate(zip(imu_ns, biased_rates, strict=True))))
    (path / "raw.mp4").write_text(f"synthetic decoder fixture for {role}", encoding="utf-8")
    write_json(path / "capture.json", {
        "status": c02.PROTOCOL, "purpose": role, "session": f"synthetic-session-{role}",
        "size": list(roll.SIZE), "fps": roll.FPS, "frames": frames, "camera": CONFIG,
        "rotate_degrees": 0, "imu_logged": len(imu_ns), "imu_queue_dropped": 0,
        "native_imu_fifo": {"overflow": 0},
        "bias": {"gyro_bias_rad_s": bias.tolist(), "first_sample_id": 20, "last_sample_id": 219},
        "day3": {"c01_manifest_sha256": c01_digest, "native_imu_sha256": NATIVE_DIGEST,
                 "frozen_c02_manifest_sha256": frozen, "clocks": c02.CLOCKS, "axes": c02.AXES},
    })
    current = cv2.Rodrigues(np.array([.18, -.21, -.08]))[0]
    rotations = [current]
    for relative in motion.visual_rotation:
        current = relative @ current
        rotations.append(current)
    board = c01_model.board_points(18.4)
    detections = [cv2.projectPoints(board, cv2.Rodrigues(R)[0], np.array([-72., -46., 340.]), K, D)[0]
                  .reshape(-1, 2) for R in rotations]
    return [xy[::-1] if i % 7 == 2 else xy for i, xy in enumerate(detections)]


class C02ExtrinsicsTest(TestCase):
    def test_fit_freeze_and_replay_independent_holdout_with_c01_pin(self):
        with TemporaryDirectory() as work, redirect_stdout(StringIO()):
            root = Path(work)
            accepted = root / "synthetic-c01"
            intrinsics = {
                "c01_intrinsics_validation": "PASS", "artifact_type": "C01_INTRINSICS_ONLY", "schema_version": 1,
                "lens_model": "opencv_pinhole_k1_k2_p1_p2_k3", "camera_signature": SIGNATURE,
                "accepted_camera_fit_manifest_sha256": c01.FIT_MANIFEST, "image_size": list(roll.SIZE),
                "K": K.tolist(), "D": D.tolist(), "board": c01.board_record("synthetic-c02", 18.4),
            }

            def write_c01(target):
                write_json(target / "intrinsics.json", intrinsics)
                experiment = read_json(target / "experiment.json")
                experiment["git"]["revision"] = c02.C01_PI_REVISION
                write_json(target / "experiment.json", experiment)
                return {"acceptance": "PASS"}

            self.assertEqual(c01.execute(accepted, "validate", write_c01), 0)
            seal = day3.digest(accepted / "SHA256SUMS")
            detections = {}

            def sealed_take(role, phase, epoch, frozen=None):
                path = root / role

                def record(target):
                    detections[path / "raw.mp4"] = synthesize_take(target, role, phase, seal, epoch, frozen)
                    return {"acceptance": "PASS"}

                self.assertEqual(c01.execute(path, f"capture-{role}", record, protocol=c02.PROTOCOL), 0)
                return path

            def decode(video, *_args):
                # The actual board solver tracks projected corners during the consumer loop.
                active_detection[:] = detections[video]
                frame = np.broadcast_to(np.uint8(0), (540, 960, 3))
                return iter([frame] * len(active_detection))

            active_detection = []
            a = sealed_take("estimate-a", .2, 2_000_000_000)
            b = sealed_take("estimate-b", 1.3, 12_000_000_000)
            frozen = root / "frozen"
            with (patch.object(c02, "C01_MANIFEST", seal), patch.object(c02, "SECONDS", SECONDS),
                  patch.object(c02, "decode_video", side_effect=decode),
                  patch.object(c01_model, "detect", side_effect=lambda _frame: active_detection.pop(0))):
                self.assertEqual(c02.main(["fit", "--c01", str(accepted), "--estimate-a", str(a),
                                           "--estimate-b", str(b), "--output", str(frozen)]), 0)
                frozen_sha = c02.c02_bundle(frozen, "fit")
                candidate = read_json(frozen / "frozen.json")
                self.assertEqual(candidate["offset_ns"], OFFSET)
                np.testing.assert_allclose(candidate["R_CI"], R_CI, atol=2e-3, rtol=0)
                self.assertEqual(candidate["c01_manifest_sha256"], seal)
                holdout = sealed_take("holdout", 2.1, 1_500_000_000, frozen_sha)
                validation = root / "validation"
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(holdout),
                                           "--frozen", str(frozen), "--output", str(validation)]), 0)
                result = read_json(validation / "extrinsics.json")
                self.assertEqual(result["frozen_c02_manifest_sha256"], frozen_sha)
                self.assertEqual((result["R_CI"], result["offset_ns"]), (candidate["R_CI"], candidate["offset_ns"]))
                self.assertEqual(c02.c02_bundle(frozen, "fit"), frozen_sha)
                self.assertEqual(c02.main(["validate", "--c01", str(accepted), "--holdout", str(a),
                                           "--frozen", str(frozen), "--output", str(root / "reused-fit")]), 2)
                (accepted / "intrinsics.json").write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    c02.accepted_intrinsics(accepted)
