#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct evs_imu_sample {
    uint64_t id, ready_ns, read_start_ns, read_complete_ns;
    uint64_t poll_count, poll_wall_ns, max_poll_wall_ns, wake_excess_ns;
    uint64_t publication_ns, publish_complete_ns, first_poll_start_ns;
    uint64_t wait_count, wait_wall_ns;
    int16_t raw[7];
} evs_imu_sample;

typedef struct evs_imu evs_imu;
evs_imu *evs_imu_open(int bus, int address, size_t capacity, int trace, char *error, size_t size);
// 1 = sample, 0 = timeout, 2 = clean stop, -1 = failure, -2 = FIFO overflow.
// Failures are reported after draining retained samples.
int evs_imu_read(evs_imu *worker, evs_imu_sample *sample, unsigned timeout_ms, char *error, size_t size);
size_t evs_imu_peak(evs_imu *worker);
void evs_imu_stop(evs_imu *worker);
void evs_imu_close(evs_imu *worker);

#ifdef __cplusplus
}
#endif
