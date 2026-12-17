# C06 synthetic XYZ LAN replay

C06 accepts the exact sealed C05 PASS run, the original host C03 XYZ fixture,
and the C04 V3D parity evidence and binary. The entry point only accepts
this synthetic clip. C02 camera–IMU calibration remains FAIL.

The direct comparison streams 150 STABILIZED frames at 960×540. The roadmap
RAW/STABILIZED trial uses the same 150-frame clip, with two synchronized
960×540 panels in a single 1920×540 H.264 raster. The panels carry the same frame ID. The left preserves the original source
pixels. The right is the C05 V3D stabilized view. Both layouts keep the C05
30 fps input schedule, 1.12× stabilized crop and clipped ±15-frame pose
window. Paired replay rectifies in the existing bounded prefetch worker, so
rectification precedes the paired admission-to-pipe measurement.

The existing C05 libyuv conversion and V4L2 `h264_v4l2m2m` submission path
feed one encoder. The Phase 3B H.264 settings use a 30-frame GOP, zero B frames,
a zero-delay MPEG-TS mux and 1,316-byte UDP packetization. FFmpeg duplicates
the live mux through its tee to a Pi reference tap and to the laptop, with no
separate encoder or pre-encoded input. Receiver buffering is a UDP socket
and a decoder pipe. The receiver binds before the Pi starts, filters on
the source IP, records the original received datagrams into a playable TS,
and observes FFmpeg `showinfo` after decode. It configures low delay, a
32,768-byte probe, a 100,000 µs analysis window and one decoder thread.
It closes the input after 1.5 s without data following the last datagram.
This idle interval delays the final decoded frames and is part of the
reported tail. No display is opened.

## Acceptance and observation boundaries

Review sender and receiver delivery for the complete 150-frame clip, input
and receiver steady cadence, and the timing and operator observation
boundaries. The cadence check reuses the C05 29.7 fps threshold with intervals
over the 120 steady frames (frame IDs 15–134, 119 timestamp intervals).
Startup and EOF are reported separately. PTS nominal cadence uses the
MPEG-TS stream time base. For the steady receiver rate, take the observed
time between the first and last of the 120 matching decode events.

Both sender and receiver preserve native logs and sealed ledgers. The
combined audit checks direct TS byte identity, equal display-order SHA-256
hashes of decoded YUV420P frames, frame counts at each stage, and a normalized
PTS sequence without drops, duplicates or reordering. It also checks the
clipped C05 pre-encode parity and 15-frame EOF flush. The tee stays part
of the timed live workload.

Pi latency is admission to complete I420 pipe write, using its own
`perf_counter_ns()`. Laptop timestamps are also local, at UDP return and
after the decoder's showinfo line is read. Report first-packet/first-decode
and last-packet/last-decode observations by event, and steady decode cadence.
The two hosts have no measured clock alignment in this experiment.
Operator-visible display behavior is outside the headless decode observation.

Use `python3 -m scripts.day3c_lan {send,receive,audit} --help` from a clean
checkout. The [handoff](../reports/handoff/D3C-C06.md) records the exact paths,
revisions, commands, trials and results.
