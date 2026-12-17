"""Synthetic full-size paired frames through the bounded LAN sender and H.264 muxer."""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from types import SimpleNamespace
from unittest import TestCase, skipUnless

import numpy as np

from embedded_video_stabilizer.capture import boottime_ns
from embedded_video_stabilizer.live_roll import ProcessedRollFrame
from scripts.lan_roll_preview import HARDWARE, SOFTWARE, SIZE, LanOutput, ffmpeg_command
from scripts.receive_lan_roll import receive, summarize


class LanRollPreviewTest(TestCase):
    def test_encoder_selection_and_receiver_gap_accounting(self):
        cmd = ffmpeg_command("ffmpeg", HARDWARE, "out.ts")
        self.assertIn(HARDWARE, cmd)
        self.assertNotIn(SOFTWARE, cmd)
        self.assertEqual(cmd[cmd.index("-video_size")+1], "1920x540")
        metrics = summarize([(0, 0, 0), (1, 1/30, 33_000_000), (2, 3/30, 100_000_000)], 0)
        self.assertEqual(metrics["pts_gap_events"], 1)
        self.assertEqual(metrics["missing_30fps_pts_slots_inside_received_range"], 1)
        self.assertEqual(metrics["fps_at_filter_observed"], 20)

    @skipUnless(shutil.which("ffmpeg"), "FFmpeg is unavailable")
    def test_synthetic_matched_pair_reaches_h264_muxer(self):
        ffmpeg = shutil.which("ffmpeg")
        encoders = subprocess.check_output([ffmpeg, "-hide_banner", "-encoders"], text=True)
        if SOFTWARE not in encoders:
            self.skipTest("FFmpeg libx264 is unavailable")
        width, height = SIZE
        raw = np.zeros((height, width//2, 4), dtype=np.uint8)
        stabilized = raw.copy()
        raw[..., 2] = 210
        stabilized[..., 1] = 210
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            stream = target / "synthetic.ts"
            sender = LanOutput(target, ffmpeg, SOFTWARE, str(stream), backend="opencv")
            with sender:
                start = monotonic()
                for i in range(18):
                    sleep(max(0, start+i/30-monotonic()))
                    stamp = boottime_ns()
                    source = SimpleNamespace(frame_id=i, sensor_ns=stamp, observed_ns=stamp, pixels=raw)
                    sender(ProcessedRollFrame(source, stabilized, stamp))
            report = sender.report()
            self.assertEqual(report["ffmpeg_returncode"], 0)
            self.assertEqual(report["muxed_frames_ffmpeg_reported"], 18)
            self.assertEqual(report["pipe"]["fully_written"], 18)
            self.assertEqual(report["pipe"]["sensor_to_pipe_complete"]["count"], 18)
            self.assertTrue(report["pipe"]["complete_accounting"])
            decoded = subprocess.check_output([
                ffmpeg, "-v", "error", "-xerror", "-i", str(stream), "-fps_mode", "passthrough",
                "-pix_fmt", "rgb24", "-threads", "1", "-f", "rawvideo", "pipe:1",
            ], timeout=10)
            frames = np.frombuffer(decoded, dtype=np.uint8).reshape((-1, height, width, 3))
            self.assertEqual(len(frames), 18)
            self.assertTrue((frames[:, 300, 300, 0] > 180).all())
            self.assertTrue((frames[:, 300, 1200, 1] > 180).all())

    @skipUnless(os.environ.get("EVS_TEST_LAN_LOOPBACK") == "1", "Opt-in host UDP loopback")
    def test_synthetic_twenty_seconds_over_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        address = f"udp://127.0.0.1:{port}?localaddr=127.0.0.1"
        width, height = SIZE
        raw = np.zeros((height, width//2, 4), dtype=np.uint8)
        stabilized = raw.copy()
        raw[..., 2] = 210
        stabilized[..., 1] = 210
        with TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as worker:
            target = Path(tmp)
            pending = worker.submit(receive, target / "receiver",
                                    address + "&sources=127.0.0.1&fifo_size=512&timeout=3000000")
            sleep(.5)
            sender = LanOutput(target, "ffmpeg", SOFTWARE, address + "&pkt_size=1316")
            with sender:
                start = monotonic()
                for i in range(600):
                    sleep(max(0, start+i/30-monotonic()))
                    stamp = boottime_ns()
                    source = SimpleNamespace(frame_id=i, sensor_ns=stamp, observed_ns=stamp, pixels=raw)
                    sender(ProcessedRollFrame(source, stabilized, stamp))
                sender.check()
            report, received = sender.report(), pending.result(timeout=8)
            print({"sender": report, "receiver": received}, flush=True)
            self.assertTrue(report["pipe"]["complete_accounting"])
            self.assertEqual(report["muxed_frames_ffmpeg_reported"], 600)
            self.assertEqual(received["ffplay_returncode"], 0)
            self.assertEqual(received["decoded_to_filter_frames"], 600)
            self.assertEqual(received["pts_gap_events"], 0)
