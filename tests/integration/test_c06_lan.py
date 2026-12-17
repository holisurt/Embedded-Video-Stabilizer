"""Frame audit, raw panel crop and transport compatibility on the host."""

from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from embedded_video_stabilizer.replay_prefetch import ReplayDecoder
from embedded_video_stabilizer.stab.warp import WarpRequest, center_zoom, warp_cpu
from scripts import day3c_headless as c05, day3c_lan as c06, lan_roll_preview


class C06LanTest(TestCase):
    def test_normalized_pts_and_payload_independently_detect_faults(self):
        tx_base, rx_base = Fraction(1, 90_000), Fraction(1, 30)
        source = [{"frame_id": n, "phase": "startup", "output_index": n, "input_pts_ns": c05.frame_pts_ns(n, 30)}
                  for n in range(4)]
        tx = [4500 + 3000 * n for n in range(4)]
        rx = [n + 17 for n in range(4)]
        rows = [{"receiver_index": n, "transport_pts": pts, "observed_decode_ns": 30_000 * n}
                for n, pts in enumerate(rx)]
        hashes = list("abcd")
        _, clean = c06.reconcile(source, rows, tx, rx, hashes, hashes, tx_base, rx_base, rx_base)
        self.assertEqual(clean["lineage_mismatches"], 0)
        self.assertEqual(clean["content_mismatches"], 0)
        _, swapped = c06.reconcile(source, rows, tx, rx, hashes, list("acbd"), tx_base, rx_base, rx_base)
        self.assertEqual(swapped["lineage_mismatches"], 0)
        self.assertEqual(swapped["content_mismatches"], 2)
        _, duplicate = c06.reconcile(source, rows, tx, [17, 18, 18, 20], hashes, hashes, tx_base, rx_base, rx_base)
        self.assertEqual(duplicate["receiver_duplicate_pts_slots"], 1)
        self.assertGreater(duplicate["lineage_mismatches"], 0)
        _, reordered = c06.reconcile(source, rows, tx, [17, 19, 18, 20], hashes, hashes, tx_base, rx_base, rx_base)
        self.assertEqual(reordered["receiver_out_of_order_pts"], 1)
        self.assertIsNone(c06.mapped_id(4501, 4500, tx_base))

    def test_pair_crop_stabilized_content_and_order(self):
        class Encoder:
            def submit(self, frame):
                self.frame = frame.copy()
                return 0, 0

        size = (96, 54)
        encoder = Encoder()
        with patch.object(c05, "SIZE", size), patch.object(c05, "COUNT", 2):
            render = c06.LanRender(None, encoder, SimpleNamespace(maps=None, support=None), paired=True)
            rng = np.random.default_rng(42)
            raw = rng.integers(0, 256, (size[1], size[0], 4), dtype=np.uint8)
            stabilized = rng.integers(0, 256, raw.shape, dtype=np.uint8)
            rectified, panel = render.prefetch_pair(raw)
            render.submit(stabilized, c05.InputFrame(0, rectified, 0, 0, 0, 0, paired_pixels=panel))
            left = encoder.frame[:, :size[0], :3]
            expected, _ = warp_cpu(raw[..., :3].copy(), WarpRequest(size, center_zoom(size, c05.ZOOM)))
            np.testing.assert_array_equal(left, expected)
            np.testing.assert_array_equal(encoder.frame[:, size[0]:], stabilized)

    def test_prefetch_keeps_paired_pixels_associated_with_each_frame(self):
        input_frames = [np.full((2, 4, 3), n, np.uint8) for n in range(1, 4)]

        def prepare(frame):
            return frame, np.asarray(frame * 2, dtype=np.uint8)

        with patch("embedded_video_stabilizer.replay_prefetch.decode_video", return_value=(r for r in input_frames)):
            with ReplayDecoder(Path("mock"), (4, 2), fps=30, capacity=1, prepare=prepare) as decoder:
                out = list(decoder)
        self.assertEqual([int(r.pixels[0, 0, 0]) for r in out], [1, 2, 3])
        self.assertEqual([int(r.paired_pixels[0, 0, 0]) for r in out], [2, 4, 6])
        self.assertTrue(all(r.prepare_ns > 0 for r in out))

    def test_single_live_encoder_and_unchanged_roll_transport(self):
        encoder = c06.LanEncoder(Path("sent.ts"), c05.SIZE, "10.42.0.2", "10.42.0.1", 5600)
        command = encoder.command()
        self.assertEqual(command.count("h264_v4l2m2m"), 1)
        self.assertIn("-map", command)
        self.assertIn("960x540", command)
        self.assertIn("pkt_size=1316", command[-1])
        self.assertIn("|", command[-1])
        roll = lan_roll_preview.ffmpeg_command("ffmpeg", "h264_v4l2m2m", lan_roll_preview.DESTINATION)
        self.assertEqual(roll[-9:], ["-muxdelay", "0", "-muxpreload", "0", "-mpegts_flags",
                                    "+resend_headers", "-f", "mpegts", lan_roll_preview.DESTINATION])
