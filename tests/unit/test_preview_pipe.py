"""Host-controlled reader tests for the rawvideo writer. No FFplay or hardware."""

from contextlib import contextmanager, redirect_stdout
import fcntl
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from embedded_video_stabilizer import day3, native_live, preview_continuation as release
from embedded_video_stabilizer.ui.preview_pipe import FramePipe


def wait_for(action):
    deadline = monotonic() + 3
    while not action():
        if monotonic() >= deadline:
            raise AssertionError("Timed out waiting for the controlled preview writer")
        sleep(.001)


@contextmanager
def controlled_pipe(size, **options):
    read, write = os.pipe()
    capacity = fcntl.fcntl(write, fcntl.F_SETPIPE_SZ, 4096)
    writer = FramePipe(write, size, **options)
    try:
        yield read, writer, capacity
    finally:
        writer.close(cancel=True)
        os.close(write)
        os.close(read)


def start_reader(fd, expected):
    observed = bytearray()

    def read():
        while len(observed) < expected:
            chunk = os.read(fd, min(65536, expected-len(observed)))
            if not chunk:
                return
            observed.extend(chunk)

    worker = Thread(target=read, daemon=True)
    worker.start()
    return worker, observed


class PreviewPipeTest(TestCase):
    def assert_drained(self, sender, reader):
        self.assertTrue(sender.close())
        reader.join(3)
        self.assertFalse(reader.is_alive())
        self.assertTrue(sender.report()["complete_accounting"], sender.report())

    def test_completes_partial_writes_without_another_camera_submission(self):
        first = b"a"*131072
        with controlled_pipe(len(first)) as (fd, sender, _):
            self.assertTrue(sender.submit(first))
            wait_for(lambda: sender.eagain > 0)
            reader, observed = start_reader(fd, len(first))
            # The frame must complete while acquisition is idle.
            wait_for(lambda: sender.written == 1)
            self.assert_drained(sender, reader)
            self.assertEqual(bytes(observed), first)
            result = sender.report()
            self.assertGreater(result["short_writes"], 1)
            self.assertEqual(result["frames_with_partial_writes"], 1)
            self.assertEqual(result["bytes_written"], len(first))

    def test_slow_reader_drops_whole_frames_without_blocking_producer(self):
        frames = [bytes([i])*32768 for i in range(23)]
        with controlled_pipe(len(frames[0]), capacity=2) as (fd, sender, _):
            sender.submit(frames[0])
            wait_for(lambda: sender.eagain > 0)
            producer = Thread(target=lambda: [sender.submit(frame) for frame in frames[1:]])
            producer.start()
            producer.join(1)
            self.assertFalse(producer.is_alive(), "backpressure blocked the producer")
            reader, observed = start_reader(fd, 3*len(frames[0]))
            self.assert_drained(sender, reader)
            self.assertEqual(bytes(observed), b"".join(frames[:3]))
            report = sender.report()
            self.assertEqual(report["queue_high_water"], 2)
            self.assertEqual(report["fully_written"], 3)
            self.assertEqual(report["rejected_before_enqueue"], 20)
            self.assertEqual(report["failed_frames"], 0)

    def test_fast_reader_at_30_fps(self):
        size, count = 960*270*4, 18
        with controlled_pipe(size) as (fd, sender, _):
            reader, observed = start_reader(fd, size*count)
            start = monotonic()
            for i in range(count):
                sleep(max(0, start+i/30-monotonic()))
                sender.submit(bytes([i])*size)
            self.assert_drained(sender, reader)
            self.assertEqual(bytes(observed), b"".join(bytes([i])*size for i in range(count)))
            self.assertEqual(sender.report()["dropped"], 0)

    def test_cancellation_finishes_partial_frame_and_discards_unsent(self):
        frame = b"a"*32768
        with controlled_pipe(len(frame), capacity=2) as (fd, sender, _):
            sender.submit(frame)
            wait_for(lambda: sender.eagain > 0)
            sender.submit(b"b"*len(frame))
            stop = Thread(target=sender.close, kwargs={"cancel": True})
            stop.start()
            wait_for(lambda: sender.cancelled)
            reader, observed = start_reader(fd, len(frame))
            stop.join(3)
            self.assertFalse(stop.is_alive())
            self.assert_drained(sender, reader)
            self.assertEqual(bytes(observed), frame)
            self.assertEqual(sender.report()["discarded_after_enqueue"], 1)
            self.assertEqual(sender.report()["partial_failed_bytes"], 0)

    def test_reader_failure_accounts_already_written_partial_bytes(self):
        read, write = os.pipe()
        capacity = fcntl.fcntl(write, fcntl.F_SETPIPE_SZ, 4096)
        sender = FramePipe(write, capacity*2)
        try:
            sender.submit(b"x"*(capacity*2))
            wait_for(lambda: sender.eagain > 0)
            sender.submit(b"y"*(capacity*2))
            os.close(read)
            read = -1
            wait_for(lambda: sender.error is not None)
            self.assertTrue(sender.close())
            result = sender.report()
            self.assertEqual(result["fully_written"], 0)
            self.assertEqual(result["failed_after_partial_write"], 1)
            self.assertEqual(result["partial_failed_bytes"], capacity)
            self.assertEqual(result["discarded_after_enqueue"], 1)
            self.assertTrue(result["complete_accounting"], result)
        finally:
            if read != -1:
                os.close(read)
            sender.close(cancel=True)
            os.close(write)

    def test_stalled_reader_shutdown_is_bounded(self):
        with controlled_pipe(131072, drain_s=.05) as (_, sender, capacity):
            sender.submit(b"x"*131072)
            wait_for(lambda: sender.eagain > 0)
            start = monotonic()
            self.assertTrue(sender.close())
            self.assertLess(monotonic()-start, .6)
            self.assertIn("deadline", sender.error)
            self.assertEqual(sender.report()["partial_failed_bytes"], capacity)
            self.assertTrue(sender.report()["complete_accounting"])

    def test_rejects_mutable_or_wrong_length_payload(self):
        with controlled_pipe(32) as (_, sender, _):
            for corrupt in (bytearray(32), b"bad"):
                with self.assertRaisesRegex(ValueError, "immutable frame"):
                    sender.submit(corrupt)


class PreviewContinuationTest(TestCase):
    def test_review_command_emits_scope_without_hardware(self):
        result = {"preview_scope_sha256": "reviewed scope"}
        with patch("sys.argv", ["native_live", "preview-review", "--workset", "/work", "--confirmed", "/confirmed",
                                "--timing", "/timing", "--suite", "/new", "--accepted-headless", "/prior"]), \
                patch.object(native_live, "approved_inputs", return_value=({}, {}, {})), \
                patch.object(release, "review", return_value=result), patch.object(day3, "require_pi") as hardware, \
                redirect_stdout(StringIO()) as stdout:
            self.assertEqual(native_live.main(), 0)
            self.assertEqual(json.loads(stdout.getvalue()), result)
            hardware.assert_not_called()

    def test_runtime_scope_rejects_protected_file_change(self):
        with TemporaryDirectory() as name:
            root = Path(name)
            (root/"src").mkdir()
            (root/"src/a.py").write_text("fixed\n")
            (root/"src/hdmi.py").write_text("changed\n")
            expected = release.digest_json({"src/a.py": day3.digest(root/"src/a.py")})
            with patch.object(release, "PROTECTED_TREE_SHA256", expected), \
                    patch.object(release, "PREVIEW_FILES", {"src/hdmi.py": None}), \
                    patch.object(release, "profile_git_state", return_value={"revision": "new", "working_tree_dirty": None}):
                self.assertIn("src/hdmi.py", release.runtime_scope(root)["runtime_diff"])
                (root/"src/a.py").write_text("tampered\n")
                with self.assertRaisesRegex(ValueError, "outside"):
                    release.runtime_scope(root)

    def test_only_sealed_accepted_headless_is_bridged(self):
        context = {"offset_ns": -3_000_000}
        with TemporaryDirectory() as name, redirect_stdout(StringIO()), \
                patch.object(day3, "profile_git_state", return_value={"revision": release.HEADLESS_REVISION}):
            root = Path(name)
            previous = None
            for stage in release.HEADLESS_STAGES:
                inputs = {"context": context, "stage": stage, "prior_manifest_sha256": previous,
                          "operator_ready": True, "approved_predecessor_sha256": previous}
                day3.run_experiment(root/stage, f"native-gpu-{stage}", lambda _: {}, inputs=inputs)
                previous = day3.digest(root/stage/"SHA256SUMS")
            self.assertEqual(native_live.prior_stage(root, "preview-stationary", context), previous)
            with patch.object(release, "HEADLESS_EVALUATION", previous), \
                    patch.object(day3, "profile_git_state", return_value={"revision": "new"}):
                self.assertEqual(release.accepted_headless(root, context)["evaluate"], previous)
                with self.assertRaises(day3.Blocked):
                    native_live.prior_stage(root, "preview-stationary", context)
                self.assertEqual(native_live.prior_stage(root, "preview-stationary", context,
                                                        preview_anchor=previous), previous)
                (root/"reference/outcome.json").write_text("{}")
                with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    release.accepted_headless(root, context)

    def test_cross_revision_path_is_rejected_for_headless_stage(self):
        with patch("sys.argv", ["native_live", "quality", "--workset", "/work", "--confirmed", "/confirmed",
                                "--timing", "/timing", "--suite", "/new", "--accepted-headless", "/prior"]), \
                patch.object(native_live, "approved_inputs", return_value=({}, {}, {})), \
                patch.object(day3, "require_pi") as hardware, redirect_stdout(StringIO()) as stdout:
            self.assertEqual(native_live.main(), 2)
            self.assertIn("HDMI stage", stdout.getvalue())
            hardware.assert_not_called()
