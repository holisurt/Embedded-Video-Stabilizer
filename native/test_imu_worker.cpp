#include "imu_worker.hpp"

#include <chrono>
#include <cstdio>
#include <stdexcept>
#include <thread>

using namespace std::chrono_literals;

namespace {
void check(bool ok, const char *reason) {
    if (!ok) throw std::runtime_error(reason);
}

class FakeBus : public evs::ImuBus {
public:
    int failure_sample = -1;
    int stalled_sample = -1;
    bool no_ready = false;
    uint8_t who = 0x68;
    std::array<uint8_t, 256> registers{};
    uint8_t read_byte(uint8_t reg) override {
        if (reg == 0x75) return who;
        if (reg != 0x3A) return registers[reg];
        return !no_ready && (++polls_ % 2 == 0);
    }
    void write_byte(uint8_t reg, uint8_t value) override { registers[reg] = value; }
    std::array<uint8_t, 14> read_burst() override {
        const int index = samples_++;
        if (index == failure_sample) throw std::runtime_error("injected burst error");
        if (index == stalled_sample) std::this_thread::sleep_for(12ms);
        return {0, 0, 0, 0, 64, 0, 0, 0, 255, 255, 128, 0, 127, 255};
    }

private:
    int polls_ = 0, samples_ = 0;
};
}

int main() {
    try {
        {
            FakeBus bus;
            bus.stalled_sample = 0;
            bus.failure_sample = 2;
            evs::ImuWorker worker(8);
            worker.start(bus, true);
            evs_imu_sample a{}, b{};
            std::string error;
            check(worker.read(a, 500, error) == 1, "first sample");
            check(worker.read(b, 500, error) == 1, "second sample");
            check(a.id == 0 && b.id == 1 && b.ready_ns-a.ready_ns >= 10000000, "observed gap kept");
            check(a.ready_ns <= a.read_start_ns && a.read_start_ns < a.read_complete_ns, "clock boundaries");
            check(a.raw[4] == -1 && a.raw[5] == -32768 && a.raw[6] == 32767, "raw signed words");
            check(b.poll_count == 2 && b.wait_count == 1 && b.wait_wall_ns >= 500000, "trace fields");
            check(worker.read(a, 500, error) == -1 && error == "injected burst error", "runtime fault");
            check(bus.registers[0x19] == 4 && bus.registers[0x1B] == 8, "MPU6050 configuration");
        }
        {
            FakeBus bus;
            evs::ImuWorker worker(1);
            worker.start(bus, false);
            std::this_thread::sleep_for(40ms);
            evs_imu_sample observation{};
            std::string error;
            check(worker.read(observation, 500, error) == 1 && observation.id == 0, "retain oldest on overflow");
            check(worker.read(observation, 500, error) == -2 && worker.peak() == 1
                  && error.find("overflow") != std::string::npos,
                  "overflow terminates explicitly");
        }
        {
            FakeBus bus;
            bus.no_ready = true;
            evs::ImuWorker worker(4);
            worker.start(bus, false);
            worker.stop();
            evs_imu_sample observation{};
            std::string error;
            check(worker.read(observation, 500, error) == 2, "cancel sleeping worker");
        }
        {
            FakeBus bus;
            bus.who = 0;
            evs::ImuWorker worker(4);
            bool rejected = false;
            try { worker.start(bus, false); } catch (const std::runtime_error &) { rejected = true; }
            check(rejected, "wrong WHO_AM_I");
        }
    } catch (const std::exception &error) {
        std::fprintf(stderr, "%s\n", error.what());
        return 1;
    }
    return 0;
}
