#include "pose.hpp"

#include <algorithm>
#include <cmath>
#include <ctime>
#include <limits>
#include <stdexcept>
#include <utility>

namespace xyz {

Ns now_ns() {
    timespec now{};
    if (clock_gettime(CLOCK_BOOTTIME, &now) != 0)
        throw std::runtime_error("CLOCK_BOOTTIME unavailable");
    return Ns{now.tv_sec} * 1'000'000'000 + now.tv_nsec;
}

Quat normalize(const Quat &q) {
    double scale = 0;
    for (double value : q.val)
        scale = std::max(scale, std::abs(value));
    if (!(scale > 0 && std::isfinite(scale)))
        throw std::runtime_error("Invalid quaternion norm");
    const auto scaled = q * (1 / scale);
    return scaled * (1 / cv::norm(scaled));
}

Quat slerp(const Quat &left, const Quat &right, double fraction) {
    const auto a = normalize(left);
    auto b = normalize(right);
    double dot = a.dot(b);
    if (dot < 0) {
        b = -b;
        dot = -dot;
    }
    if (dot > 0.9995)
        return normalize((1-fraction)*a + fraction*b);
    const auto angle = std::acos(dot);
    return normalize((std::sin((1-fraction)*angle)*a + std::sin(fraction*angle)*b)
                     * (1/std::sin(angle)));
}

Quat integrate(const Quat &q, const Vec3 &mean_rate_rad_s, double dt_s) {
    const auto v = -dt_s * mean_rate_rad_s;
    const double angle = cv::norm(v) / 2;
    const double factor = angle == 0 ? 0.5 : 0.5 * std::sin(angle) / angle;
    const auto delta = normalize(Quat{std::cos(angle), factor*v[0], factor*v[1], factor*v[2]});
    const Vec3 a{delta[1], delta[2], delta[3]}, b{q[1], q[2], q[3]};
    const auto vector = delta[0]*b + q[0]*a + a.cross(b);
    auto result = normalize(Quat{delta[0]*q[0] - a.dot(b), vector[0], vector[1], vector[2]});
    return result.dot(q) < 0 ? -result : result;
}

Mat3 rotation(const Quat &q) {
    const auto n = normalize(q);
    const double w=n[0], x=n[1], y=n[2], z=n[3];
    return {1-2*(y*y+z*z), 2*(x*y-z*w), 2*(x*z+y*w),
            2*(x*y+z*w), 1-2*(x*x+z*z), 2*(y*z-x*w),
            2*(x*z-y*w), 2*(y*z+x*w), 1-2*(x*x+y*y)};
}

Mat3 center_zoom(double zoom) {
    return {zoom, 0, (1-zoom)*(width-1)/2,
            0, zoom, (1-zoom)*(height-1)/2,
            0, 0, 1};
}

PoseStream::PoseStream(Profile profile, Vec3 bias_rad_s, Sink sink)
    : profile_(profile), bias_(bias_rad_s), sink_(std::move(sink)),
      crop_(center_zoom(profile.zoom)), inverse_intrinsics_(profile.intrinsics.inv()) {}

void PoseStream::push_imu(const Sample &sample) {
    if (sample.id <= last_imu_id_ || sample.ready_ns < 0 ||
        sample.ready_ns > std::numeric_limits<Ns>::max() - std::max(Ns{0}, profile_.offset_ns) || closed_)
        throw std::runtime_error("Invalid IMU source order or timestamp");
    const Ns mapped = sample.ready_ns + profile_.offset_ns;
    const auto *previous = imu_.empty() ? nullptr : &imu_.back();
    const Ns dt = previous ? mapped - previous->camera_ns : 0;
    if (previous && (mapped <= previous->camera_ns || dt <= 0))
        throw std::runtime_error("IMU timestamps must strictly increase");
    for (const auto rate : sample.rate_rad_s.val)
        if (!std::isfinite(rate))
            throw std::runtime_error("Nonfinite IMU rate");

    const auto missing = previous ? sample.id - last_imu_id_ - 1 : 0;
    stats_.missing_imu += missing;
    stats_.gaps += dt >= imu_gap_ns;
    stats_.invalid_imu += !sample.valid;
    ++stats_.imu;
    const auto rate = profile_.camera_from_imu * (sample.rate_rad_s - bias_);
    std::optional<Quat> q;
    if (sample.valid) {
        if (!previous || !previous->pose || dt >= imu_gap_ns || missing) {
            ++imu_segment_;
            q = Quat{1, 0, 0, 0};
        } else {
            q = integrate(*previous->pose, (rate + last_rate_)*0.5, dt*1e-9);
        }
    }
    imu_.push_back({mapped, imu_segment_, q});
    if (imu_.size() > imu_capacity)
        imu_.pop_front();
    last_imu_id_ = sample.id;
    last_rate_ = rate;
    associate();
}

void PoseStream::push_frame(Frame frame) {
    if (closed_ || frame.id <= last_frame_id_ || frame.sensor_ns <= last_frame_ns_)
        throw std::runtime_error("Camera source IDs and timestamps must strictly increase");
    stats_.source_holes += frame.id - last_frame_id_ - 1;
    last_frame_id_ = frame.id;
    last_frame_ns_ = frame.sensor_ns;
    ++stats_.frames;
    if (waiting_.size() + pending_.size() >= frame_capacity) {
        Decision decision;
        decision.frame = std::move(frame);
        decision.status = "dropped";
        decision.reason = "frame_buffer_full";
        decision.ready_ns = now_ns();
        decision.phase = "stream";
        sink_(std::move(decision));
        return;
    }
    waiting_.push_back(std::move(frame));
    stats_.peak_frames = std::max(stats_.peak_frames, waiting_.size() + pending_.size());
    associate();
}

std::optional<Quat> PoseStream::pose_at(Ns sensor_ns, bool eof, int &segment, std::string &reason) const {
    if (imu_.empty() || sensor_ns > imu_.back().camera_ns) {
        if (eof)
            reason = "no_future_imu_support";
        return {};
    }
    if (sensor_ns < imu_.front().camera_ns) {
        reason = stats_.imu > imu_.size() ? "imu_history_expired" : "before_imu_support";
        return {};
    }
    const auto right = std::lower_bound(imu_.begin(), imu_.end(), sensor_ns,
                                      [](const auto &entry, Ns ns) { return entry.camera_ns < ns; });
    const auto left = right == imu_.begin() ? imu_.end() : std::prev(right);
    const bool left_matches = left != imu_.end() && left->segment == right->segment && left->pose;
    segment = right->segment;
    if (right->pose && sensor_ns == right->camera_ns) {
        const auto next = std::next(right);
        if (left_matches || (next != imu_.end() && next->segment == right->segment && next->pose))
            return right->pose;
        if (next == imu_.end() && !eof)
            return {};
    } else if (right->pose && left_matches) {
        const double fraction = double(sensor_ns-left->camera_ns) / (right->camera_ns-left->camera_ns);
        return slerp(*left->pose, *right->pose, fraction);
    }
    reason = "imu_discontinuity";
    return {};
}

void PoseStream::associate(bool eof) {
    while (!waiting_.empty()) {
        int segment = -1;
        std::string reason;
        const Ns start = now_ns();
        const auto q = pose_at(waiting_.front().sensor_ns, eof, segment, reason);
        if (!q && reason.empty())
            return;
        const Ns associated = now_ns();
        auto frame = std::move(waiting_.front());
        waiting_.pop_front();
        if (!q) {
            drain(eof);
            Decision decision;
            decision.frame = std::move(frame);
            decision.status = "invalid";
            decision.reason = std::move(reason);
            decision.associated_ns = associated;
            decision.pose_ns = associated-start;
            decision.ready_ns = now_ns();
            decision.phase = eof ? "tail" : "stream";
            sink_(std::move(decision));
            continue;
        }
        if (segment != active_segment_) {
            drain(false);
            active_segment_ = segment;
        }
        pending_.push_back({std::move(frame), normalize(*q), associated, associated-start});
        if (pending_.size() > profile_.lookahead)
            emit_pose("stream");
    }
}

void PoseStream::emit_pose(const char *phase, bool before_discontinuity) {
    const Ns start = now_ns();
    Decision decision;
    decision.lookahead_sensor_ns = pending_.back().frame.sensor_ns;
    decision.lookahead_observed_ns = pending_.back().frame.observed_ns;
    decision.latest_arrival_ns = pending_.back().frame.arrival_ns;
    decision.measured = pending_.front().pose;
    decision.associated_ns = pending_.front().associated_ns;
    decision.frame = std::move(pending_.front().frame);
    decision.status = "stabilized";
    decision.phase = phase;
    Quat sum{};
    const auto align = [&](const Quat &q) { sum += q.dot(decision.measured) < 0 ? -q : q; };
    for (const auto &q : history_)
        align(q);
    for (const auto &item : pending_)
        align(item.pose);
    sum *= 1.0 / (history_.size() + pending_.size());
    // Independent IMU segments cannot share poses. Fade the correction to the
    // common RAW crop at each side of an internal cut, using only supported poses.
    auto distance = profile_.lookahead;
    if (follows_discontinuity_)
        distance = std::min(distance, history_.size());
    if (before_discontinuity)
        distance = std::min(distance, pending_.size()-1);
    auto strength = profile_.strength;
    if (distance < profile_.lookahead) {
        const double fraction = double(distance) / double(profile_.lookahead);
        strength *= fraction*fraction*(3-2*fraction);
    }
    decision.smoothed = slerp(decision.measured, normalize(sum), strength);
    // Forward source to output. The renderer inverts this once for inverse sampling.
    decision.forward = crop_ * (((profile_.intrinsics * rotation(decision.smoothed))
                        * rotation(decision.measured).t()) * inverse_intrinsics_);
    history_.push_back(decision.measured);
    if (history_.size() > profile_.lookahead)
        history_.pop_front();
    decision.pose_ns = pending_.front().pose_ns + now_ns() - start;
    pending_.pop_front();
    decision.ready_ns = now_ns();
    sink_(std::move(decision));
}

void PoseStream::drain(bool end_of_stream) {
    while (!pending_.empty())
        emit_pose(end_of_stream ? "tail" : "segment", !end_of_stream);
    if (!end_of_stream && active_segment_ != -1)
        follows_discontinuity_ = true;
    history_.clear();
    active_segment_ = -1;
}

void PoseStream::finish() {
    if (closed_)
        return;
    closed_ = true;
    associate(true);
    drain(true);
}

}  // namespace xyz
