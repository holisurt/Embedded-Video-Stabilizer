"""Synthetic camera/encoder boundaries for the C02 shutter trial."""

from contextlib import nullcontext, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from embedded_video_stabilizer import day3, temporary_rig as roll
from embedded_video_stabilizer.capture import CameraFrame, CameraSource
from embedded_video_stabilizer.recording import read_json, rows
from scripts import c02_shutter as shutter, day3c_extrinsics as c02
from tests.integration.test_c02_extrinsics import CONFIG, SIGNATURE


class ShutterTest(TestCase):
    def test_camera_controls_preserve_auto_and_report_actual_gains(self):
        pixels = np.zeros((540, 960, 4), dtype=np.uint8)
        request = Mock()
        request.get_metadata.return_value = {
            "SensorTimestamp": 1_000_000_000, "ExposureTime": 8992, "AnalogueGain": 3.5, "DigitalGain": 1.1,
        }
        request.request.buffers = {"main": SimpleNamespace(metadata=SimpleNamespace(sequence=10))}
        request.stream_map = {"main": "main"}

        for fixed in (None, 9000):
            with self.subTest(fixed=fixed):
                pi = Mock()
                pi.camera_configuration.return_value = {
                    "main": {"size": (960, 540), "format": "XRGB8888", "stride": 3840, "framesize": 2073600},
                    "buffer_count": 4,
                }
                pi.camera_controls = dict.fromkeys(("ExposureTimeMode", "ExposureTime", "AnalogueGainMode"))
                mapped = lambda *_args, **_kwargs: nullcontext(SimpleNamespace(array=pixels))
                modules = {"libcamera": SimpleNamespace(Transform=Mock()),
                           "picamera2": SimpleNamespace(MappedArray=mapped, Picamera2=lambda: pi, Preview=Mock())}
                with patch.dict(sys.modules, modules):
                    with CameraSource((960, 540), fps=30, capacity=1, rotate_180=False, observe=Mock(),
                                      limit_frames=1, fixed_exposure_us=fixed) as camera:
                        pi.post_callback(request)
                        frame = next(camera.frames())
                self.assertEqual(pi.create_video_configuration.call_args.kwargs["controls"],
                                 {"FrameDurationLimits": (33333, 33333)})
                if fixed is None:
                    pi.set_controls.assert_not_called()
                else:
                    pi.set_controls.assert_called_once_with(
                        {"ExposureTimeMode": 1, "ExposureTime": 9000, "AnalogueGainMode": 0})
                self.assertEqual((frame.exposure_us, frame.analogue_gain, frame.digital_gain), (8992, 3.5, 1.1))

    def test_cli_seals_matched_arms_and_flags_mislabeled_exposure(self):
        intrinsics = {"camera_signature": SIGNATURE, "board": {"id": "synthetic-checkerboard"}}
        pixels = np.zeros((540, 960, 4), dtype=np.uint8)
        crop = (688, 700, 1920, 1080)
        misses = {"auto": {10, 178, 179, 180, 181}, "fixed-9ms": {70}}

        for effective_us in (8992, 11000):
            with self.subTest(effective_us=effective_us), TemporaryDirectory() as work, redirect_stdout(StringIO()):
                root = Path(work)
                output = root / "shutter"

                def camera_source(*_args, **options):
                    fixed = options.get("fixed_exposure_us")
                    self.assertEqual(options["limit_frames"], 330)
                    self.assertTrue(options["verify_transform"])

                    def frames():
                        for i in range(330):
                            stamp = 1_000_000_000 + 33_333_333 * i
                            yield CameraFrame(i, i+10, stamp, 24_000 if fixed is None else effective_us, stamp+1,
                                              crop, pixels, analogue_gain=2.0 if fixed is None else 5.0,
                                              digital_gain=None if fixed is None else 1.2)
                    return nullcontext(SimpleNamespace(configuration=CONFIG, frames=frames,
                                                       captured=330, dropped=0, error=None))

                def decode(path, *_args):
                    for i in range(330):
                        yield np.full((1, 1, 3), i in misses[path.parent.name], dtype=np.uint8)

                def detect(frame):
                    return None if frame[0, 0, 0] else np.zeros((54, 2), dtype=np.float32)

                encoder = Mock()
                with (patch.object(c02, "accepted_intrinsics", return_value=intrinsics),
                      patch.object(day3, "require_pi"),
                      patch.object(day3, "require_ready") as ready,
                      patch.object(shutter, "CameraSource", side_effect=camera_source) as camera,
                      patch.object(shutter, "HardwareEncoder", return_value=nullcontext(encoder)),
                      patch.object(shutter, "verify_video", return_value={"decoded_frames": 330}),
                      patch.object(shutter, "decode_video", side_effect=decode),
                      patch.object(shutter.c01_model, "detect", side_effect=detect)):
                    self.assertEqual(c02.main(["shutter-test", "--c01", str(root / "c01"),
                                               "--output", str(output)]), int(effective_us == 11000))
                    self.assertEqual(ready.call_count, 2)
                    self.assertNotIn("fixed_exposure_us", camera.call_args_list[0].kwargs)
                    self.assertEqual(camera.call_args_list[1].kwargs["fixed_exposure_us"], 9000)
                    self.assertEqual(encoder.submit.call_count, 660)
                    self.assertEqual(c02.main(["shutter-test", "--c01", str(root / "c01"),
                                               "--output", str(output / "nested")]), 2)
                    self.assertEqual(camera.call_count, 2)
                summary = read_json(output / "comparison.json")
                auto, fixed = (summary["arms"][arm] for arm in ("auto", "fixed-9ms"))
                self.assertEqual(auto["motion"]["detection_rate"], 236 / 240)
                self.assertEqual(fixed["motion"]["detection_rate"], 239 / 240)
                self.assertEqual(auto["motion"]["longest_detection_miss"],
                                 {"frames": 4, "first_frame_id": 178, "last_frame_id": 181})
                self.assertEqual(auto["by_phase"]["PITCH"]["longest_detection_miss"]["frames"], 2)
                self.assertEqual(auto["by_phase"]["YAW"]["longest_detection_miss"]["frames"], 2)
                self.assertEqual(fixed["motion"]["exposure_us"]["median"], effective_us)
                self.assertEqual(fixed["motion"]["analogue_gain"]["median"], 5.0)
                self.assertEqual(fixed["motion"]["digital_gain"]["median"], 1.2)
                self.assertEqual(len(list(rows(output / "auto" / "detections.csv"))), 330)
                self.assertEqual((output / "SHA256SUMS").read_text(), day3.evidence_manifest(output))
