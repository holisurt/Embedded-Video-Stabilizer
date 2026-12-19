#pragma once

#include "io.hpp"

#include <condition_variable>
#include <exception>
#include <mutex>
#include <thread>

namespace xyz {

class Rectifier {
public:
    explicit Rectifier(const Profile &profile);
    cv::Mat apply(const cv::Mat &pixels) const;
    cv::Mat mask(const Mat3 &inverse) const;

private:
    cv::Mat map1_, map2_, support_, invalid_;
    int safe_border_ = 0;
    bool fully_supported(const Mat3 &inverse) const;
};

struct RenderConfig {
    fs::path output;
    std::string backend;
    bool hardware;
    bool paired;
    bool dump;
    bool stamp;
    std::string udp;
    std::string i420;
    double zoom;
};

struct RenderStats {
    std::size_t submitted = 0, invalid = 0, dropped = 0, peak = 0;
    std::string renderer;
};

class RenderLane {
public:
    RenderLane(RenderConfig config, const Rectifier &rectifier);
    RenderLane(const RenderLane &) = delete;
    RenderLane &operator=(const RenderLane &) = delete;
    ~RenderLane();
    void push(Decision decision);
    void finish();
    const RenderStats &stats() const { return stats_; }

private:
    void run();
    RenderConfig config_;
    const Rectifier &rectifier_;
    std::mutex mutex_;
    std::condition_variable changed_;
    std::deque<Decision> queue_;
    RenderStats stats_;
    std::exception_ptr failure_;
    bool started_ = false, closing_ = false, cancelled_ = false;
    std::thread thread_;
};

void write_metrics(const fs::path &out, const Profile &profile, const RenderLane &lane,
                   const PoseStream &stream, Ns start_ns, Ns imu_pose_ns, Ns decode_ns,
                   std::size_t capture_drops = 0, std::size_t capture_peak = 0, std::size_t imu_peak = 0,
                   std::size_t sequence_missing = 0, std::size_t startup_frames = 0);

}  // namespace xyz
