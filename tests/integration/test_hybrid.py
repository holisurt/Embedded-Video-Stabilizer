"""Actual native EGL bridge test when a built shared library is provided."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Event
import unittest
import numpy as np

from embedded_video_stabilizer.gpu import NativeWarp
from embedded_video_stabilizer.stab.warp import WarpRequest

from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.encode import verify_video
from embedded_video_stabilizer.hybrid import run_synthetic
from embedded_video_stabilizer.recording import rows
from embedded_video_stabilizer.synthetic import generate_dataset

ROOT = Path(__file__).resolve().parents[2]


class VideoVerificationTest(unittest.TestCase):
    def test_strict_decode_count_and_profile(self):
        with TemporaryDirectory() as temporary:
            clip = Path(temporary) / "known.mp4"
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=size=64x32:rate=30",
                "-frames:v", "7", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip),
            ], check=True, timeout=30)
            under_test = verify_video(clip, size=(64, 32), fps=30, frames=7)
            self.assertEqual(under_test["nb_read_frames"], "7")
            with self.assertRaisesRegex(RuntimeError, "reported 7 frames"):
                verify_video(clip, size=(64, 32), fps=30, frames=8)
            with self.assertRaisesRegex(RuntimeError, "submitted profile"):
                verify_video(clip, size=(64, 32), fps=25, frames=7)


class HybridBridgeTest(unittest.TestCase):
    @unittest.skipUnless(os.getenv("EVS_NATIVE_LIBRARY"), "Build native backend and set EVS_NATIVE_LIBRARY")
    def test_real_egl_synthetic_tail_and_lineage(self):
        config = load_config(ROOT / "configs/default.toml")
        config["camera"].update(width=160, height=96)
        with TemporaryDirectory(dir=ROOT / "outputs") as temporary:
            dataset = Path(temporary) / "dataset"
            output = Path(temporary) / "out"
            output.mkdir()
            generate_dataset(dataset, config, scenario="shake", seed=16, seconds=1)
            report = run_synthetic(
                dataset, output, config, library=Path(os.environ["EVS_NATIVE_LIBRARY"]),
                backend="egl_gles", encoded=False, paced=False, geometry_only=False,
                allow_host_renderer="EVS_REQUIRE_V3D" not in os.environ, stop=Event(),
            )
            self.assertEqual(report["emitted_frames"], 30)
            self.assertEqual(report["peak_pending_frames"], 16)
            self.assertEqual(report["replay_prefetch_capacity"], 7)
            self.assertLessEqual(report["replay_prefetch_observed_peak"], 7)
            self.assertIsNotNone(report["output"]["stages"]["decode_ns"])
            self.assertEqual(report["output"]["drain_frames"], 15)
            self.assertEqual([int(row["frame_id"]) for row in rows(output / "orientations.csv")], list(range(30)))


    @unittest.skipUnless(os.getenv("EVS_NATIVE_LIBRARY"), "Build native backend and set EVS_NATIVE_LIBRARY")
    def test_padded_input_bounds_and_channel_identity(self):
        size = (80, 48)
        storage = np.zeros((48, 88, 4), dtype=np.uint8)
        pixels = storage[:, :80, :]
        pixels[:] = [20, 80, 160, 17]
        request = WarpRequest(size, np.eye(3))
        with NativeWarp(Path(os.environ["EVS_NATIVE_LIBRARY"]), size,
                        require_v3d="EVS_REQUIRE_V3D" in os.environ) as native:
            frame, _ = native.process(pixels, request, frame_id=0)
            np.testing.assert_array_equal(frame[..., :3], pixels[..., :3])
            self.assertTrue(np.all(frame[..., 3] == 255))
            bad = np.lib.stride_tricks.as_strided(pixels, shape=pixels.shape, strides=(360, 4, 1))
            with self.assertRaisesRegex(ValueError, "storage extent"):
                native.process(bad, request, frame_id=1)
