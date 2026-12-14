"""Actual native EGL bridge test when a built shared library is provided."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from embedded_video_stabilizer.config import load_config
from embedded_video_stabilizer.hybrid import run_synthetic
from embedded_video_stabilizer.recording import rows
from embedded_video_stabilizer.synthetic import generate_dataset

ROOT = Path(__file__).resolve().parents[2]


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
