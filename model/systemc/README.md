# SystemC camera timing example

Run `scripts/smoke_test_host.sh` from the repository root. The smoke script obtains flags with `pkg-config --cflags --libs systemc` and builds `camera_timing.cpp` as C++17. The example schedules exactly five frame events at 33.333 ms intervals, reaching 166.665 ms of simulated time. It checks the count and final timestamp and exits nonzero on a mismatch.

Use this example to verify the host build and event timing. The later project model will include the IMU stream, timestamp alignment, processing latency, bounded queues, backpressure and encoder output.
