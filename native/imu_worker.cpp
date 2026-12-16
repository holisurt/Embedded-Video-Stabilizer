#include "imu_worker.hpp"

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <fcntl.h>
#include <linux/i2c-dev.h>
#include <linux/i2c.h>
#include <memory>
#include <stdexcept>
#include <sys/ioctl.h>
#include <system_error>
#include <time.h>
#include <unistd.h>

namespace {

constexpr uint64_t poll_wait_ns = 500000;

uint64_t now_ns() {
    timespec time{};
    if (clock_gettime(CLOCK_BOOTTIME, &time) != 0)
        throw std::system_error(errno, std::generic_category(), "CLOCK_BOOTTIME");
    return static_cast<uint64_t>(time.tv_sec)*1000000000ULL + static_cast<uint64_t>(time.tv_nsec);
}

size_t capacity_checked(size_t capacity) {
    if (capacity < 1 || capacity > 1024)
        throw std::invalid_argument("Native IMU FIFO capacity must be in [1, 1024]");
    return capacity;
}

class LinuxBus : public evs::ImuBus {
public:
    LinuxBus(int bus, int address) {
        if (bus < 0 || address < 0 || address > 127)
            throw std::invalid_argument("Invalid I2C bus or address");
        fd_ = open(("/dev/i2c-" + std::to_string(bus)).c_str(), O_RDWR | O_CLOEXEC);
        if (fd_ < 0) throw std::system_error(errno, std::generic_category(), "Opening the MPU6050 I2C device");
        if (ioctl(fd_, I2C_SLAVE, static_cast<unsigned long>(address)) < 0) {
            const int code = errno;
            close(fd_);
            throw std::system_error(code, std::generic_category(), "Selecting the MPU6050 I2C address");
        }
    }

    ~LinuxBus() override { close(fd_); }

    uint8_t read_byte(uint8_t reg) override {
        i2c_smbus_data data{};
        transfer(reg, I2C_SMBUS_READ, I2C_SMBUS_BYTE_DATA, data);
        return data.byte;
    }

    void write_byte(uint8_t reg, uint8_t value) override {
        i2c_smbus_data data{};
        data.byte = value;
        transfer(reg, I2C_SMBUS_WRITE, I2C_SMBUS_BYTE_DATA, data);
    }

    std::array<uint8_t, 14> read_burst() override {
        i2c_smbus_data data{};
        data.block[0] = 14;
        transfer(0x3B, I2C_SMBUS_READ, I2C_SMBUS_I2C_BLOCK_DATA, data);
        if (data.block[0] != 14) throw std::runtime_error("MPU6050 burst has an unexpected length");
        std::array<uint8_t, 14> raw{};
        std::copy_n(data.block+1, raw.size(), raw.begin());
        return raw;
    }

private:
    int fd_;

    void transfer(uint8_t reg, uint8_t direction, uint32_t kind, i2c_smbus_data &data) {
        i2c_smbus_ioctl_data request{direction, reg, kind, &data};
        if (ioctl(fd_, I2C_SMBUS, &request) < 0)
            throw std::system_error(errno, std::generic_category(), "MPU6050 I2C register " + std::to_string(reg));
    }
};

void message(char *dst, size_t size, const char *error) {
    if (dst && size) std::snprintf(dst, size, "%s", error);
}

}

namespace evs {

ImuWorker::ImuWorker(size_t capacity) : ring_(capacity_checked(capacity)) {}

ImuWorker::~ImuWorker() {
    stop();
    if (thread_.joinable()) thread_.join();
}

void ImuWorker::start(ImuBus &bus, bool trace) {
    thread_ = std::thread([this, &bus, trace] { poll(bus, trace); });
    std::unique_lock<std::mutex> lock(mutex_);
    changed_.wait(lock, [this] { return started_ || finished_; });
    if (!started_) throw std::runtime_error(error_);
}

void ImuWorker::stop() {
    {
        std::lock_guard<std::mutex> lock(mutex_);
        stop_ = true;
    }
    changed_.notify_all();
}

void ImuWorker::poll(ImuBus &bus, bool trace) {
    try {
        if (bus.read_byte(0x75) != 0x68) throw std::runtime_error("Unexpected MPU6050 WHO_AM_I");
        constexpr uint8_t config[][2] = {
            {0x6B, 1}, {0x6C, 0}, {0x19, 4}, {0x1A, 3}, {0x1B, 8}, {0x1C, 0}, {0x37, 0}, {0x38, 1},
        };
        for (const auto &entry : config) {
            bus.write_byte(entry[0], entry[1]);
            if (bus.read_byte(entry[0]) != entry[1]) throw std::runtime_error("MPU6050 register verification failed");
        }
        bus.read_byte(0x3A);
        {
            std::lock_guard<std::mutex> lock(mutex_);
            started_ = true;
        }
        changed_.notify_all();
        uint64_t last_ready = now_ns();
        uint64_t id = 0;
        evs_imu_sample sample{};
        while (true) {
            {
                std::lock_guard<std::mutex> lock(mutex_);
                if (stop_) break;
            }
            const uint64_t poll_start = trace ? now_ns() : 0;
            const bool ready = (bus.read_byte(0x3A) & 1) != 0;
            const uint64_t observed = now_ns();
            if (trace) {
                if (sample.poll_count++ == 0) sample.first_poll_start_ns = poll_start;
                const uint64_t elapsed = observed-poll_start;
                sample.poll_wall_ns += elapsed;
                sample.max_poll_wall_ns = std::max(sample.max_poll_wall_ns, elapsed);
            }
            if (!ready) {
                if (observed-last_ready > 500000000ULL) throw std::runtime_error("MPU6050 data-ready timed out");
                const uint64_t wait_start = trace ? now_ns() : 0;
                std::unique_lock<std::mutex> lock(mutex_);
                if (changed_.wait_for(lock, std::chrono::nanoseconds(poll_wait_ns), [this] { return stop_; })) break;
                lock.unlock();
                if (trace) {
                    const uint64_t elapsed = now_ns()-wait_start;
                    ++sample.wait_count;
                    sample.wait_wall_ns += elapsed;
                    if (elapsed > poll_wait_ns)
                        sample.wake_excess_ns = std::max(sample.wake_excess_ns, elapsed-poll_wait_ns);
                }
                continue;
            }
            sample.id = id++;
            sample.ready_ns = last_ready = observed;
            sample.read_start_ns = now_ns();
            const auto raw = bus.read_burst();
            sample.read_complete_ns = now_ns();
            for (size_t i = 0; i < 7; ++i) {
                const int value = 256*raw[2*i] + raw[2*i+1];
                sample.raw[i] = static_cast<int16_t>(value >= 32768 ? value-65536 : value);
            }
            const uint64_t publish_start = trace ? now_ns() : 0;
            {
                std::lock_guard<std::mutex> lock(mutex_);
                if (count_ == ring_.size()) {
                    overflow_ = true;
                    throw std::runtime_error("Native MPU6050 FIFO overflow at observation " + std::to_string(sample.id));
                }
                if (trace) {
                    sample.publish_complete_ns = now_ns();
                    sample.publication_ns = sample.publish_complete_ns-publish_start;
                }
                ring_[(head_+count_)%ring_.size()] = sample;
                ++count_;
                peak_ = std::max(peak_, count_);
            }
            changed_.notify_all();
            sample = {};
        }
    } catch (const std::exception &error) {
        std::lock_guard<std::mutex> lock(mutex_);
        error_ = error.what();
    }
    {
        std::lock_guard<std::mutex> lock(mutex_);
        finished_ = true;
    }
    changed_.notify_all();
}

int ImuWorker::read(evs_imu_sample &sample, unsigned timeout_ms, std::string &error) {
    std::unique_lock<std::mutex> lock(mutex_);
    changed_.wait_for(lock, std::chrono::milliseconds(timeout_ms), [this] { return count_ || finished_; });
    if (count_) {
        sample = ring_[head_];
        head_ = (head_+1)%ring_.size();
        --count_;
        return 1;
    }
    if (!error_.empty()) {
        error = error_;
        return overflow_ ? -2 : -1;
    }
    return finished_ ? 2 : 0;
}

size_t ImuWorker::peak() {
    std::lock_guard<std::mutex> lock(mutex_);
    return peak_;
}

}

struct evs_imu {
    LinuxBus bus;
    evs::ImuWorker worker;
    evs_imu(int bus_number, int address, size_t capacity) : bus(bus_number, address), worker(capacity) {}
};

extern "C" evs_imu *evs_imu_open(int bus, int address, size_t capacity, int trace, char *error, size_t size) {
    try {
        auto handle = std::make_unique<evs_imu>(bus, address, capacity);
        handle->worker.start(handle->bus, trace != 0);
        return handle.release();
    } catch (const std::exception &failure) {
        message(error, size, failure.what());
        return nullptr;
    }
}

extern "C" int evs_imu_read(evs_imu *handle, evs_imu_sample *sample, unsigned timeout, char *error, size_t size) {
    try {
        if (!handle || !sample) throw std::invalid_argument("Missing native IMU handle or sample");
        std::string reason;
        const int status = handle->worker.read(*sample, timeout, reason);
        if (status < 0) message(error, size, reason.c_str());
        return status;
    } catch (const std::exception &failure) {
        message(error, size, failure.what());
        return -1;
    }
}

extern "C" void evs_imu_stop(evs_imu *handle) { if (handle) handle->worker.stop(); }
extern "C" size_t evs_imu_peak(evs_imu *handle) { return handle ? handle->worker.peak() : 0; }
extern "C" void evs_imu_close(evs_imu *handle) { delete handle; }
