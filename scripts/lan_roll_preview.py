"""Send a 20-second Prototype V1 RAW/STABILIZED preview over Ethernet."""

import argparse
from itertools import pairwise
from pathlib import Path
from queue import Empty, Full, Queue
import shutil
import subprocess
from threading import Event, Thread

from embedded_video_stabilizer import day3, live_roll, native_live, preview_continuation
from embedded_video_stabilizer import temporary_rig as roll
from embedded_video_stabilizer.capture import boottime_ns
from embedded_video_stabilizer.encode.i420 import I420Converter
from embedded_video_stabilizer.encode.mpegts import PACKET_SIZE, TRANSPORT_OPTIONS
from embedded_video_stabilizer.live_roll_media import PAIR_CAPACITY, PendingPair, comparison
from embedded_video_stabilizer.recording import profile_git_state, write_json, write_rows
from embedded_video_stabilizer.telemetry import percentiles_ns
from embedded_video_stabilizer.ui.preview_pipe import FramePipe

SIZE = (2 * roll.SIZE[0], roll.SIZE[1])
FRAMES = roll.SECONDS * roll.FPS
DESTINATION = f"udp://10.42.0.1:5600?localaddr=10.42.0.2&pkt_size={PACKET_SIZE}"
HARDWARE = "h264_v4l2m2m"
SOFTWARE = "libx264"


def ffmpeg_command(ffmpeg: str, encoder: str, destination: str) -> list[str]:
    options = (["-num_output_buffers", "8", "-num_capture_buffers", "8"] if encoder == HARDWARE else
               ["-preset", "ultrafast", "-tune", "zerolatency", "-threads", "2"])
    return [
        ffmpeg, "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose",
        "-stats_period", "0.5", "-progress", "pipe:1",
        "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", f"{SIZE[0]}x{SIZE[1]}",
        "-framerate", str(roll.FPS), "-i", "pipe:0", "-an", "-c:v", encoder,
        *options, "-b:v", str(2 * roll.roll_config()["encode"]["bitrate_bps"]), "-g", str(roll.FPS), "-bf", "0",
        *TRANSPORT_OPTIONS, "-f", "mpegts", destination,
    ]


class LanOutput:
    """Compose off the GPU worker and hand immutable I420 frames to FramePipe."""

    def __init__(self, target: Path, ffmpeg: str, encoder: str, destination: str, *, backend: str = "libyuv"):
        self.target, self.encoder = target, encoder
        self.command = ffmpeg_command(ffmpeg, encoder, destination)
        self.converter = I420Converter(SIZE, backend)
        self.pending: Queue[PendingPair] = Queue(PAIR_CAPACITY)
        self.closing, self.cancel = Event(), Event()
        self.offered = self.pair_drops = self.peak = 0
        self.last_offered_id = -1
        self.failure: Exception | None = None
        self.records: list[tuple[int, int, int, int, int, bool]] = []
        self.progress: list[tuple[int, int, str]] = []
        self.pipe: FramePipe | None = None
        self.process: subprocess.Popen | None = None
        self.hardware_verified = False

    def __enter__(self):
        with (self.target / "lan-ffmpeg.log").open("x", encoding="utf-8") as log:
            self.process = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=log, bufsize=0)
        try:
            self.pipe = FramePipe(self.process.stdin.fileno(), SIZE[0] * SIZE[1] * 3 // 2,
                                  capacity=PAIR_CAPACITY, reader_alive=lambda: self.process.poll() is None)
            self.progress_worker = Thread(target=self.read_progress, name="lan-ffmpeg-progress")
            self.progress_worker.start()
            self.worker = Thread(target=self.compose, name="lan-compose")
            self.worker.start()
        except BaseException:
            self.process.kill()
            self.process.wait()
            if self.pipe is not None:
                self.pipe.close(cancel=True)
            self.process.stdin.close()
            if hasattr(self, "progress_worker") and self.progress_worker.ident is not None:
                self.progress_worker.join()
            self.process.stdout.close()
            raise
        return self

    def check(self) -> None:
        if self.failure is not None:
            raise RuntimeError("LAN output worker failed") from self.failure
        if self.pipe.error is not None or self.process.poll() is not None:
            raise RuntimeError("LAN preview encoder or writer failed. See lan-ffmpeg.log.")

    def __call__(self, processed: live_roll.ProcessedRollFrame) -> None:
        source = processed.source
        if not self.last_offered_id < source.frame_id < FRAMES:
            raise ValueError("LAN input requires strictly increasing take-local frame IDs")
        self.last_offered_id = source.frame_id
        self.offered += 1
        try:
            self.pending.put_nowait(PendingPair(source.frame_id, source.sensor_ns, source.observed_ns,
                                                processed.completion_boottime_ns, boottime_ns(),
                                                source.pixels, processed.pixels.copy()))
        except Full:
            self.pair_drops += 1
        self.peak = max(self.peak, self.pending.qsize())

    def compose(self) -> None:
        try:
            while not self.cancel.is_set() and not (self.closing.is_set() and self.pending.empty()):
                try:
                    pair = self.pending.get(timeout=.01)
                except Empty:
                    continue
                panel = comparison(pair.raw, pair.stabilized)
                payload = self.converter.convert(panel).tobytes()
                offered_ns = boottime_ns()
                accepted = self.pipe.submit(payload, source_ns=pair.sensor_ns)
                self.records.append((pair.frame_id, pair.sensor_ns, pair.gpu_done_ns, pair.enqueued_ns,
                                     offered_ns, accepted))
        except Exception as error:
            self.failure = error

    def read_progress(self) -> None:
        try:
            with self.process.stdout as source:
                frames = 0
                for line in source:
                    key, _, value = line.decode(errors="replace").strip().partition("=")
                    if key == "frame":
                        frames = int(value)
                    elif key == "progress":
                        self.progress.append((boottime_ns(), frames, value))
        except (OSError, ValueError) as error:
            self.failure = error

    def __exit__(self, exc_type, *_exc) -> None:
        if exc_type is not None:
            self.cancel.set()
        self.closing.set()
        self.worker.join()
        if (not self.pipe.close(cancel=self.cancel.is_set()) or self.pipe.error is not None):
            self.process.kill()
            self.pipe.close(cancel=True)
        self.process.stdin.close()
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.progress_worker.join()
        if self.encoder == HARDWARE:
            log = (self.target / "lan-ffmpeg.log").read_text(errors="replace")
            self.hardware_verified = "Using device /dev/video11" in log and "bcm2835-codec" in log

    def report(self) -> dict:
        write_rows(self.target / "lan-frames.csv",
                   ("frame_id", "sensor_ns", "gpu_done_ns", "pair_enqueued_ns", "pipe_offer_ns", "pipe_accepted"),
                   self.records)
        write_rows(self.target / "lan-progress.csv", ("observed_boottime_ns", "frames", "progress"), self.progress)
        pipe = self.pipe.report() if self.pipe is not None else {}
        accepted = [row for row in self.records if row[-1]]
        deltas = [b[0] - a[0] for a, b in pairwise(accepted)]
        sensor_steps = [b[1]-a[1] for a, b in pairwise(accepted)]
        steady = [row for row in self.progress if row[1] > 0 and row[2] == "continue"]
        fps = ((steady[-1][1] - steady[0][1]) * 1e9 / (steady[-1][0] - steady[0][0])
               if len(steady) >= 2 and steady[-1][0] > steady[0][0] else None)
        sent = self.progress[-1][1] if self.progress and self.progress[-1][2] == "end" else None
        return {
            "profile": {"panel_size": list(roll.SIZE), "composite_size": list(SIZE), "nominal_fps": roll.FPS,
                        "duration_s": roll.SECONDS, "expected_pairs": FRAMES},
            "clock": "Pi CLOCK_BOOTTIME",
            "encoder": self.encoder, "pi_hardware_verified": self.hardware_verified,
            "ffmpeg_returncode": self.process.returncode if self.process is not None else None,
            "muxed_frames_ffmpeg_reported": sent, "mux_fps_sampled": fps,
            "gpu_pairs_offered": self.offered, "pair_queue_dropped": self.pair_drops,
            "pair_queue_capacity": self.pending.maxsize, "pair_queue_high_water": self.peak,
            "pairs_without_pipe_offer": self.offered - self.pair_drops - len(self.records),
            "source_ids_missing_before_pipe_accept": FRAMES-len(accepted),
            "source_id_gap_events_inside_pipe_accepted_range": sum(d > 1 for d in deltas),
            "sensor_gap_events_over_50ms_between_pipe_accepted_pairs": sum(d > roll.FRAME_GAP_NS for d in sensor_steps),
            "sensor_interval_between_pipe_accepted_pairs": percentiles_ns(sensor_steps),
            "expected_minus_muxed_frames": FRAMES - sent if sent is not None else None,
            "gpu_done_to_pipe_offer": percentiles_ns(row[4]-row[2] for row in self.records),
            "pipe": pipe, "worker_error": day3.error_description(self.failure),
            "physical_display_latency_ns": None, "cross_host_latency_ns": None,
        }


def run(args, ffmpeg: str, fit: dict, context: dict, seals: dict) -> int:
    target = args.output
    target.mkdir(parents=True, exist_ok=False)
    write_json(target / "lan-config.json", {
        "git": profile_git_state(), "context": context, "accepted_headless_manifests": seals,
        "operator_ready": True, "ffmpeg_command": ffmpeg_command(ffmpeg, args.encoder, DESTINATION),
    })
    tap = None
    summary = {"acceptance": "FAIL"}
    try:
        tap = LanOutput(target, ffmpeg, args.encoder, DESTINATION)
        with tap:
            metrics = live_roll.execute(target, "roll", fit, args.library, native_imu_library=args.imu_library,
                                        gpu_dispatch="worker", matched_optical_workload=True,
                                        processed_output=tap, check_output=tap.check)
            if metrics["acceptance"] != "PASS":
                tap.cancel.set()
        summary = {"upstream_acceptance": metrics["acceptance"], "acceptance": metrics["acceptance"]}
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        summary = {"acceptance": "BLOCKED", "reason": day3.error_description(error)}
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyboardInterrupt) as error:
        summary["reason"] = day3.error_description(error)
    finally:
        if tap is not None:
            report = tap.report()
            write_json(target / "lan-metrics.json", report)
            if summary["acceptance"] == "PASS":
                pipe = report["pipe"]
                if (not pipe["complete_accounting"] or pipe["failed_frames"] or pipe["writer_error"]
                        or report["worker_error"] or report["ffmpeg_returncode"] != 0
                        or report["pairs_without_pipe_offer"] or report["gpu_pairs_offered"] != FRAMES
                        or report["muxed_frames_ffmpeg_reported"] != pipe["fully_written"]
                        or pipe["fully_written"] < .9 * FRAMES
                        or (args.encoder == HARDWARE and not report["pi_hardware_verified"])):
                    summary |= {"acceptance": "FAIL", "reason": "LAN sender gate failed. See lan-metrics.json."}
        write_json(target / "lan-outcome.json", summary)
        (target / "SHA256SUMS").write_text(day3.evidence_manifest(target), encoding="utf-8")
    print(summary["acceptance"], target, flush=True)
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[summary["acceptance"]]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("workset", "confirmed", "timing", "accepted-headless", "output", "library", "imu-library"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--approve-sha256", required=True, help="Reviewed accepted headless evaluation seal")
    parser.add_argument("--encoder", choices=(HARDWARE, SOFTWARE), default=HARDWARE)
    args = parser.parse_args()
    try:
        day3.require_pi()
        roots = (args.workset, args.confirmed, args.timing, args.accepted_headless)
        if args.output.exists() or any(args.output.resolve().is_relative_to(root.resolve()) for root in roots):
            raise day3.Blocked("Choose a fresh output directory outside the approved evidence")
        fit, context, _ = native_live.approved_inputs(args.workset, args.confirmed, args.timing)
        seals = preview_continuation.accepted_headless(args.accepted_headless, context)
        if args.approve_sha256 != seals["evaluate"]:
            raise day3.Blocked("Supply the reviewed accepted headless evaluation seal")
        native_live.require_library(args.library, context["screening_gpu_sha256"])
        native_live.require_library(args.imu_library, context["native_imu_sha256"])
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise day3.Blocked("FFmpeg is unavailable")
        native_live.require_library(Path(ffmpeg), context["raw_encoder"]["ffmpeg_sha256"])
        encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                  timeout=5, check=True).stdout
        if not any(line.split()[1:2] == [args.encoder] for line in encoders.splitlines()):
            raise day3.Blocked(f"FFmpeg encoder unavailable: {args.encoder}")
        day3.require_ready("Experimental LAN roll preview. Confirm Technical Lead review and start the laptop receiver.",
                           "Startup bias followed by 600 camera frames at nominal 30 FPS.",
                           "Hold still for bias and the first 4 seconds, roll gently for 12 seconds, then hold for 4 seconds.")
        return run(args, ffmpeg, fit, context, seals)
    except (day3.Blocked, FileNotFoundError, PermissionError) as error:
        print(f"BLOCKED {day3.error_description(error)}", flush=True)
        return 2
    except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as error:
        print(f"FAIL {day3.error_description(error)}", flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
