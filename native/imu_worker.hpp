#pragma once
#include "imu_worker.h"

#include <array>
#include <condition_variable>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

namespace evs {

class ImuBus {
public:
    virtual ~ImuBus() = default;
    virtual uint8_t read_byte(uint8_t reg) = 0;
    virtual void write_byte(uint8_t reg, uint8_t value) = 0;
    virtual std::array<uint8_t, 14> read_burst() = 0;
};

class ImuWorker {
public:
    explicit ImuWorker(size_t capacity);
    ~ImuWorker();
    void start(ImuBus &bus, bool trace);
    void stop();
    int read(evs_imu_sample &sample, unsigned timeout_ms, std::string &error);
    size_t peak();

private:
    void poll(ImuBus &bus, bool trace);
    std::vector<evs_imu_sample> ring_;
    size_t head_ = 0, count_ = 0, peak_ = 0;
    std::mutex mutex_;
    std::condition_variable changed_;
    bool started_ = false, stop_ = false, finished_ = false, overflow_ = false;
    std::string error_;
    std::thread thread_;
};

}
