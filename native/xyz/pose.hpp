#pragma once

#include <opencv2/core.hpp>

#include <cstdint>
#include <deque>
#include <functional>
#include <optional>
#include <string>

namespace xyz {

using Ns = std::int64_t;
using Vec3 = cv::Vec3d;
using Quat = cv::Vec4d;  // Hamilton, wxyz, world to camera.
using Mat3 = cv::Matx33d;

inline constexpr Ns imu_gap_ns = 10'000'000;
inline constexpr int frame_capacity = 24;
inline constexpr int imu_capacity = 192;
inline constexpr int width = 960;
inline constexpr int height = 540;
inline constexpr int fps = 30;
inline const cv::Size size{width, height};

Ns now_ns();

struct Profile {
    Ns offset_ns;
    double zoom;
    std::size_t lookahead;
    double strength;
    Mat3 camera_from_imu;
    Mat3 intrinsics;
    cv::Vec<double, 5> distortion;
};

struct Sample {
    std::int64_t id;
    Ns ready_ns;
    Ns available_ns;
    Vec3 rate_rad_s;
    bool valid;
};

struct Frame {
    std::int64_t id = 0;
    Ns sensor_ns = 0;
    Ns observed_ns = 0;
    Ns arrival_ns = 0;
    Ns input_queue_ns = 0;
    Ns rectify_ns = 0;
    cv::Mat rectified;
};

struct Decision {
    Frame frame;
    std::string status;
    std::string reason;
    Quat measured{}, smoothed{};
    Mat3 forward{};
    Ns lookahead_sensor_ns = 0;
    Ns lookahead_observed_ns = 0;
    Ns latest_arrival_ns = 0;
    Ns associated_ns = 0;
    Ns ready_ns = 0;
    Ns pose_ns = 0;
    std::string phase;
};

struct PoseStats {
    std::size_t frames = 0, imu = 0, gaps = 0, missing_imu = 0, invalid_imu = 0;
    std::size_t source_holes = 0, peak_frames = 0;
};

Quat normalize(const Quat &q);
Quat slerp(const Quat &left, const Quat &right, double fraction);
Quat integrate(const Quat &q, const Vec3 &mean_rate_rad_s, double dt_s);
Mat3 center_zoom(double zoom);
Mat3 rotation(const Quat &q);

class PoseStream {
public:
    using Sink = std::function<void(Decision)>;
    PoseStream(Profile profile, Vec3 bias_rad_s, Sink sink);
    void push_imu(const Sample &sample);
    void push_frame(Frame frame);
    void finish();
    const PoseStats &stats() const { return stats_; }
    bool waiting_for_imu() const { return !waiting_.empty(); }

private:
    struct ImuPose {
        Ns camera_ns;
        int segment;
        std::optional<Quat> pose;
    };
    struct Associated {
        Frame frame;
        Quat pose;
        Ns associated_ns;
        Ns pose_ns;
    };

    std::optional<Quat> pose_at(Ns sensor_ns, bool eof, int &segment, std::string &reason) const;
    void associate(bool eof = false);
    void emit_pose(const char *phase, bool before_discontinuity = false);
    void drain(bool end_of_stream);

    Profile profile_;
    Vec3 bias_;
    Sink sink_;
    Mat3 crop_, inverse_intrinsics_;
    std::deque<ImuPose> imu_;
    std::deque<Frame> waiting_;
    std::deque<Associated> pending_;
    std::deque<Quat> history_;
    PoseStats stats_;
    std::int64_t last_imu_id_ = -1, last_frame_id_ = -1;
    Ns last_frame_ns_ = -1;
    Vec3 last_rate_{};
    int imu_segment_ = -1, active_segment_ = -1;
    bool follows_discontinuity_ = false, closed_ = false;
};

}  // namespace xyz
