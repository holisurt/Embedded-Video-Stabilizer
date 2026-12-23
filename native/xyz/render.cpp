#include "render.hpp"
#include "direct_api.h"
#include "dmabuf_encoder.hpp"
#include <cstdlib>
#include <memory>
#include "raw_crop.hpp"
#include "warp.h"

#ifdef XYZ_WITH_CAMERA
#include <libyuv/convert.h>
#endif
#include <opencv2/calib3d.hpp>
#include <opencv2/imgproc.hpp>
#include <sys/resource.h>

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <stdexcept>
#include <utility>

namespace xyz {
namespace {

constexpr std::size_t render_capacity = 33;
constexpr int warp_flags = cv::INTER_LINEAR | cv::WARP_INVERSE_MAP;

class Warper {
public:
    Warper(const std::string &backend, const Rectifier &rectifier)
        : rectifier_(rectifier), gpu_(nullptr, evs_destroy), renderer_("OpenCV CPU") {
        if (backend != "cpu") {
            if (backend != "gles" && backend != "v3d")
                throw std::runtime_error("Backend must be cpu, gles or v3d");
            char error[512]{};
            evs_warp *context = nullptr;
            if (evs_create(width, height, backend == "v3d", &context, error, sizeof(error)) != EVS_OK)
                throw std::runtime_error(error);
            gpu_.reset(context);
            renderer_ = evs_renderer(gpu_.get());
        }
    }
    const std::string &renderer() const { return renderer_; }
    void apply(const cv::Mat &input, const Mat3 &inverse, std::int64_t id,
               cv::Mat &output, cv::Mat &mask, evs_timing &timing) {
        mask = rectifier_.mask(inverse);
        if (gpu_) {
            output.create(size, CV_8UC4);
            char error[512]{};
            if (evs_process(gpu_.get(), id, EVS_BGRX8888, input.data, input.total()*input.elemSize(),
                            static_cast<int>(input.step), EVS_BGRA8888, output.data,
                            output.total()*output.elemSize(), static_cast<int>(output.step),
                            inverse.val, &timing, error, sizeof(error)) != EVS_OK)
                throw std::runtime_error(error);
            cv::extractChannel(output, mask_channel_, 3);
            cv::bitwise_and(mask, mask_channel_, mask);
        } else {
            cv::warpPerspective(input, output, inverse, size, warp_flags);
            constexpr double epsilon = 1e-9;
            for (int y = 0; y < height; ++y) {
                auto *row = mask.ptr<std::uint8_t>(y);
                for (int x = 0; x < width; ++x) {
                    const auto w = inverse(2,0)*x + inverse(2,1)*y + inverse(2,2);
                    const auto sx = (inverse(0,0)*x + inverse(0,1)*y + inverse(0,2)) / w;
                    const auto sy = (inverse(1,0)*x + inverse(1,1)*y + inverse(1,2)) / w;
                    if (!(sx >= -epsilon && sx <= width-1+epsilon && sy >= -epsilon && sy <= height-1+epsilon))
                        row[x] = 0;
                }
            }
        }
        cv::compare(mask, 0, invalid_, cv::CMP_EQ);
        output.setTo(cv::Scalar::all(0), invalid_);
    }
    void init_direct(const std::vector<int> &fds, int stride, bool paired) {
        char error[1024]{};
        if (!gpu_ || exp_b2b_init(gpu_.get(), static_cast<unsigned>(fds.size()), fds.data(), stride, paired, error, sizeof(error)) != EVS_OK)
            throw std::runtime_error(std::string("GPU direct init: ")+error);
    }
    exp_b2b_stats direct(const cv::Mat &input, const Mat3 &inverse, unsigned slot, const cv::Mat &raw_panel) {
        const auto support = rectifier_.mask(inverse);
        exp_b2b_stats s{};
        char error[1024]{};
        if (exp_b2b_render(gpu_.get(), slot, input.data, static_cast<int>(input.step), inverse.val,
                           support.data, static_cast<int>(support.step), raw_panel.data, raw_panel.empty()?0:static_cast<int>(raw_panel.step), &s, error, sizeof(error)) != EVS_OK)
            throw std::runtime_error(std::string("GPU direct render: ")+error);
        return s;
    }
private:
    const Rectifier &rectifier_;
    std::unique_ptr<evs_warp, decltype(&evs_destroy)> gpu_;
    std::string renderer_;
    cv::Mat mask_channel_, invalid_;
};

void stamp(cv::Mat panel, const std::string &label, std::int64_t id) {
    cv::rectangle(panel, {0, 0, 420, 29}, {18, 18, 18, 255}, cv::FILLED);
    cv::putText(panel, label + " #" + std::to_string(id), {8, 21}, cv::FONT_HERSHEY_SIMPLEX,
                0.56, {245, 245, 245, 255}, 1, cv::LINE_AA);
    constexpr int first = width - 14*8 - 6;
    for (int i = 0; i < 14; ++i) {
        const double value = i == 0 || (i != 13 && ((id >> (i-1)) & 1)) ? 235 : 16;
        cv::rectangle(panel, {first+8*i, 6, 8, 16}, {value, value, value, 255}, cv::FILLED);
    }
}

void convert(const cv::Mat &input, cv::Mat &i420, const std::string &backend) {
#ifdef XYZ_WITH_CAMERA
    if (backend == "libyuv") {
        const int w = input.cols, h = input.rows;
        i420.create(h*3/2, w, CV_8UC1);
        auto *y = i420.data;
        auto *u = y + w*h;
        auto *v = u + w*h/4;
        if (libyuv::ARGBToI420(input.data, static_cast<int>(input.step), y, w, u, w/2, v, w/2, w, h))
            throw std::runtime_error("libyuv ARGBToI420 failed");
        return;
    }
#endif
    if (backend != "opencv")
        throw std::runtime_error("I420 backend unavailable: " + backend);
    cv::cvtColor(input, i420, cv::COLOR_BGRA2YUV_I420);
}

void write_pixels(std::ofstream &out, const cv::Mat &image) {
    out.write(reinterpret_cast<const char *>(image.data), image.total()*image.elemSize());
}

}  // namespace

Rectifier::Rectifier(const Profile &profile) {
    cv::Mat x, y;
    cv::initUndistortRectifyMap(profile.intrinsics, profile.distortion, cv::Mat(), profile.intrinsics,
                               size, CV_32FC1, x, y);
    support_ = cv::Mat::ones(size, CV_32FC1);
    invalid_ = cv::Mat::zeros(size, CV_8UC1);
    for (int row = 0; row < height; ++row) {
        for (int col = 0; col < width; ++col) {
            const float sx = x.at<float>(row, col), sy = y.at<float>(row, col);
            if (!(sx >= 0 && sx <= width-1 && sy >= 0 && sy <= height-1)) {
                support_.at<float>(row,col) = 0;
                invalid_.at<std::uint8_t>(row,col) = 255;
                safe_border_ = std::max(safe_border_, 2+std::min({row,col,height-1-row,width-1-col}));
            }
        }
    }
    cv::convertMaps(x, y, map1_, map2_, CV_16SC2);
}

cv::Mat Rectifier::apply(const cv::Mat &pixels) const {
    cv::Mat rectified;
    cv::remap(pixels, rectified, map1_, map2_, cv::INTER_LINEAR);
    rectified.setTo(cv::Scalar::all(0), invalid_);
    return rectified;
}

bool Rectifier::fully_supported(const Mat3 &inverse) const {
    const bool positive = inverse(2,2) > 0;
    for (const auto &corner : {Vec3{0,0,1}, Vec3{width-1,0,1}, Vec3{0,height-1,1}, Vec3{width-1,height-1,1}}) {
        const Vec3 point = inverse * corner;
        if (std::abs(point[2]) <= 1e-9 || (point[2] > 0) != positive)
            return false;
        const double x = point[0]/point[2], y = point[1]/point[2];
        if (x < safe_border_ || x > width-1-safe_border_ || y < safe_border_ || y > height-1-safe_border_)
            return false;
    }
    return true;
}

cv::Mat Rectifier::mask(const Mat3 &inverse) const {
    // Without a pole, the projective image is within the convex hull of its corners.
    if (fully_supported(inverse))
        return cv::Mat(size, CV_8UC1, cv::Scalar(255));
    cv::Mat mapped, valid;
    cv::warpPerspective(support_, mapped, inverse, size, warp_flags);
    cv::compare(mapped, 1.0, valid, cv::CMP_GE);
    return valid;
}

RenderLane::RenderLane(RenderConfig config, const Rectifier &rectifier)
    : config_(std::move(config)), rectifier_(rectifier) {
    thread_ = std::thread([this] {
        try {
            run();
        } catch (...) {
            std::lock_guard lock(mutex_);
            failure_ = std::current_exception();
            changed_.notify_all();
        }
    });
    std::unique_lock lock(mutex_);
    changed_.wait(lock, [this] { return started_ || failure_; });
    if (failure_) {
        lock.unlock();
        thread_.join();
        std::rethrow_exception(failure_);
    }
}

RenderLane::~RenderLane() {
    if (thread_.joinable()) {
        {
            std::lock_guard lock(mutex_);
            cancelled_ = true;
            changed_.notify_all();
        }
        thread_.join();
    }
}

void RenderLane::push(Decision decision) {
    std::unique_lock lock(mutex_);
    // Offline work may wait on a full render queue. Live fails explicitly.
    if (config_.udp.empty())
        changed_.wait(lock, [this] { return queue_.size() < render_capacity || failure_; });
    if (failure_)
        std::rethrow_exception(failure_);
    if (queue_.size() >= render_capacity)
        throw std::runtime_error("Live render queue overflow at frame " + std::to_string(decision.frame.id) +
                                 " (depth " + std::to_string(queue_.size()) + ", phase " + decision.phase + ")");
    queue_.push_back(std::move(decision));
    stats_.peak = std::max(stats_.peak, queue_.size());
    changed_.notify_all();
}

void RenderLane::finish() {
    {
        std::lock_guard lock(mutex_);
        closing_ = true;
        changed_.notify_all();
    }
    thread_.join();
    if (failure_)
        std::rethrow_exception(failure_);
}

void RenderLane::run() {
    Warper warper(config_.backend, rectifier_);
    const int output_width = width*(config_.paired ? 2 : 1);
    auto ledger = output_file(config_.output / "frames.csv");
    ledger << "frame_id,sensor_ns,observed_ns,status,reason,phase,output_index,lookahead_sensor_ns,"
              "lookahead_observed_ns,arrival_ns,latest_arrival_ns,associated_ns,ready_ns,render_start_ns,"
              "submitted_ns,input_queue_ns,pose_ns,rectify_ns,warp_ns,upload_ns,draw_ns,readback_ns,compose_ns,"
              "i420_ns,pipe_ns,valid_pixels,qw,qx,qy,qz,sw,sx,sy,sz,h00,h01,h02,h10,h11,h12,h20,h21,h22,render_queue_depth\n";
    ledger << std::setprecision(17);
    std::ofstream pixels, valid;
    if (config_.dump) {
        pixels = output_file(config_.output / "preencode.bgra", true);
        valid = output_file(config_.output / "valid.mask", true);
    }
    const auto file = config_.output / (config_.udp.empty() ? "stabilized.mp4" : "sent.ts");
    const char *exp_env = std::getenv("EVS_EXP05C1B1");
    const bool exp_direct = exp_env && std::string(exp_env) == "1";
    const char *b2b_env = std::getenv("EVS_EXP05C1B2B");
    const bool b2b = b2b_env && std::string(b2b_env) == "1";
    const char *audit_env=std::getenv("EVS_NICAM_AUDIT");
    const bool audit=audit_env && std::string(audit_env)=="1";
    if (b2b && (!exp_direct || config_.backend != "v3d"))
        throw std::runtime_error("DEMO04 direct requires V3D and V4L2 DMA-BUF encoder");
    if(exp_direct && (config_.stamp || config_.dump))
        throw std::runtime_error("DEMO04 requires --stamp no --dump no; audit uses SHA256, not full dumps");
    if(audit && (!exp_direct || !config_.udp.empty()))
        throw std::runtime_error("DEMO04 hash audit requires offline DMA-BUF path");
    std::ofstream direct_csv;
    std::unique_ptr<Pipe> encoder, mux;
    std::unique_ptr<exp05c1b1::Encoder> direct_encoder;
    if (exp_direct) {
        if (!config_.hardware)
            throw std::runtime_error("DEMO04 requires hardware encoder");
        if(!config_.udp.empty()){
            if(file.string().find_first_of("|[]\\'")!=std::string::npos)
                throw std::runtime_error("Invalid tee path");
            const std::string fmt="[f=mpegts:flush_packets=1:max_delay=0:mpegts_flags=+resend_headers]";
            // The hardware encoder already produced H.264; FFmpeg only packetizes it.
            std::vector<std::string> cmd{"ffmpeg","-nostdin","-hide_banner","-loglevel","warning","-n",
                "-fflags","+genpts","-f","h264","-framerate","30","-probesize","32768","-analyzeduration","100000",
                "-i","pipe:0","-map","0:v:0","-an","-c:v","copy",
                "-bsf:v","setts=pts=N:dts=N:duration=1:time_base=1/30","-f","tee",fmt+config_.udp+"|"+fmt+file.string()};
            mux=std::make_unique<Pipe>(cmd,Pipe::Direction::write,config_.output/"mux.log");
        }
        std::function<void(const uint8_t*,size_t)> sink;
        if(mux) sink=[&](const uint8_t* data,size_t n){mux->write(data,n);};
        direct_encoder = std::make_unique<exp05c1b1::Encoder>(config_.output, output_width, height,
                                                           [] { return now_ns(); }, !b2b || audit, sink, audit);
        if (b2b) {
            if (direct_encoder->raw_pitch() != static_cast<unsigned>(output_width*4) || direct_encoder->raw_size() != static_cast<unsigned>(output_width*height*4))
                throw std::runtime_error("B2B requires exact validated stride and sizeimage");
            warper.init_direct(direct_encoder->raw_fds(), static_cast<int>(direct_encoder->raw_pitch()), config_.paired);
            direct_csv = output_file(config_.output/"gpu_direct.csv");
            direct_csv << "output_index,frame_id,slot,input_upload_ns,mask_upload_ns,draw_ns,gpu_finish_ns,count_ns,audit_read_ns,valid_pixels,ready_ns\n";
        }
    } else {
        encoder = std::make_unique<Pipe>(encoder_command(output_width, config_.hardware, file, config_.udp),
                 Pipe::Direction::write, config_.output/"encoder.log", config_.output/"encoder-progress.txt");
    }
    const Mat3 paired_crop = center_zoom(paired_crop_zoom);
    std::optional<RawCrop> raw_crop;
    if (config_.paired)
        raw_crop.emplace(paired_crop_zoom * config_.zoom);
    {
        std::lock_guard lock(mutex_);
        stats_.renderer = warper.renderer();
        if(exp_direct)stats_.renderer += b2b ? " / DEMO04 GPU-to-DMA-BUF" : " / DEMO04 BGR4 copy";
        started_ = true;
        changed_.notify_all();
    }
    cv::Mat canvas(height, output_width, CV_8UC4), output, mask, i420;
    for (;;) {
        Decision decision;
        std::size_t queue_depth = 0;
        {
            std::unique_lock lock(mutex_);
            changed_.wait(lock, [this] { return !queue_.empty() || closing_ || cancelled_; });
            if (cancelled_)
                return;
            if (queue_.empty())
                break;
            queue_depth = queue_.size();
            decision = std::move(queue_.front());
            queue_.pop_front();
            changed_.notify_all();
        }
        const Ns render_start = now_ns();
        const auto &frame = decision.frame;
        Ns submitted = 0, warp_ns = 0, compose_ns = 0, i420_ns = 0, pipe_ns = 0;
        int valid_pixels = 0;
        evs_timing timing{};
        const bool keep = decision.status == "stabilized";
        Mat3 forward;
        if (keep) {
            // Crop in the framed output coordinates, then sample the input once.
            forward = config_.paired ? paired_crop * decision.forward : decision.forward;
            const auto inverse = forward.inv();
            if (b2b) {
                cv::Mat raw_panel;
                if(config_.paired){raw_panel=canvas(cv::Rect(0,0,width,height));raw_crop->apply(frame.rectified,raw_panel);}
                exp_b2b_stats s{};
                unsigned slot = 0;
                Ns ready = 0, audit_ns = 0;
                submitted = direct_encoder->write_gpu(stats_.submitted, [&](unsigned i,int fd,const void* mapped,unsigned stride) {
                    slot = i;
                    s = warper.direct(frame.rectified, inverse, i, raw_panel);
                    valid_pixels = static_cast<int>(s.valid_pixels);
                    timing.upload_submit_ns = s.input_upload_ns;
                    timing.draw_submit_ns = s.draw_ns;
                    // readback_ns refers to full image readback. Compact count is logged separately.
                    timing.readback_ns = 0;
                    if(bool(mapped)!=audit)throw std::runtime_error("Unexpected CPU mapping in direct path");
                    ready = now_ns();
                });
                warp_ns = ready-render_start; // includes slot acquisition, CPU support mask, GPU and compact count (audit if enabled)
                pipe_ns = submitted-ready; // actual QBUF and lock wait; not a raw pipe
                direct_csv << stats_.submitted << ',' << frame.id << ',' << slot << ',' << s.input_upload_ns << ','
                    << s.mask_upload_ns << ',' << s.draw_ns << ',' << s.gpu_finish_ns << ',' << s.count_ns << ','
                    << audit_ns << ',' << valid_pixels << ',' << ready << '\n';
                if (!direct_csv) throw std::runtime_error("B2B GPU CSV write failed");
            } else {
            warper.apply(frame.rectified, inverse, frame.id, output, mask, timing);
            valid_pixels = cv::countNonZero(mask);
            const Ns warped = now_ns();
            warp_ns = warped-render_start;
            if (config_.dump) {
                write_pixels(pixels, output);
                write_pixels(valid, mask);
            }
            const Ns compose_start = now_ns();
            if (config_.paired) {
                auto raw = canvas(cv::Rect(0, 0, width, height));
                raw_crop->apply(frame.rectified, raw);
                if(!exp_direct) stamp(raw, "RAW / SAME CROP", frame.id);
            }
            auto stabilized = canvas(cv::Rect(output_width-width, 0, width, height));
            output.copyTo(stabilized);
            if (!exp_direct && (config_.stamp || config_.paired))
                stamp(stabilized, "XYZ / STABILIZED", frame.id);
            const Ns composed = now_ns();
            compose_ns = composed-compose_start;
            if (direct_encoder) {
                // Keep the exact original CPU canvas, including validity mask.
                // No extra GPU rendering or upload. Return actual QBUF timestamp.
                submitted = direct_encoder->write(canvas.data, canvas.step[0], stats_.submitted);
                pipe_ns = submitted-composed; // candidate: slot wait + BGRA->RGBA copy + QBUF, not a pipe
            } else {
                convert(canvas, i420, config_.i420);
                const Ns converted = now_ns();
                i420_ns = converted-composed;
                encoder->write(i420.data, i420.total());
                submitted = now_ns();
                pipe_ns = submitted-converted;
            }
            } // original CPU readback / copy branch
        } else if (decision.status == "invalid") {
            ++stats_.invalid;
        } else {
            ++stats_.dropped;
        }
        ledger << frame.id << ',' << frame.sensor_ns << ',' << frame.observed_ns << ',' << decision.status
               << ',' << decision.reason << ',' << decision.phase << ',';
        if (keep)
            ledger << stats_.submitted++;
        ledger << ',' << decision.lookahead_sensor_ns << ',' << decision.lookahead_observed_ns << ','
               << frame.arrival_ns << ',' << decision.latest_arrival_ns << ',' << decision.associated_ns << ','
               << decision.ready_ns << ',' << render_start << ',' << submitted << ',' << frame.input_queue_ns << ','
               << decision.pose_ns << ',' << frame.rectify_ns << ',' << warp_ns << ',' << timing.upload_submit_ns
               << ',' << timing.draw_submit_ns << ',' << timing.readback_ns << ',' << compose_ns << ','
               << i420_ns << ',' << pipe_ns << ',' << valid_pixels;
        if (keep) {
            for (const auto &q : {decision.measured, decision.smoothed})
                for (const auto value : q.val)
                    ledger << ',' << value;
            for (const auto value : forward.val)
                ledger << ',' << value;
        } else {
            ledger << std::string(17, ',');
        }
        ledger << ',' << queue_depth << '\n';
    }
    if (b2b) { direct_csv.close(); if (!direct_csv) throw std::runtime_error("B2B GPU CSV flush failed"); }
    ledger.close();
    if (config_.dump) {
        pixels.close();
        valid.close();
    }
    if (direct_encoder) {direct_encoder->finish(); if(mux)mux->finish();}
    else encoder->finish();
    if (!stats_.submitted)
        throw std::runtime_error("No supported frames were submitted");
}

void write_metrics(const fs::path &out, const Profile &profile, const RenderLane &lane,
                   const PoseStream &stream, Ns start_ns, Ns imu_pose_ns, Ns decode_ns,
                   std::size_t capture_drops, std::size_t capture_peak, std::size_t imu_peak,
                   std::size_t sequence_missing, std::size_t startup_frames) {
    rusage self{}, children{};
    getrusage(RUSAGE_SELF, &self);
    getrusage(RUSAGE_CHILDREN, &children);
    const auto cpu_ms = [](const rusage &r) {
        return (r.ru_utime.tv_sec + r.ru_stime.tv_sec)*1000.0 +
            (r.ru_utime.tv_usec + r.ru_stime.tv_usec)/1000.0;
    };
    const auto &pose = stream.stats();
    const auto &render = lane.stats();
    auto *obj = json_object_new_object();
    Json json(obj, json_object_put);
    const auto save = [&](const char *key, std::int64_t value) {
        json_object_object_add(obj, key, json_object_new_int64(value));
    };
    json_object_object_add(obj, "renderer", json_object_new_string(render.renderer.c_str()));
    json_object_object_add(obj, "cpu_self_ms", json_object_new_double(cpu_ms(self)));
    json_object_object_add(obj, "cpu_children_ms", json_object_new_double(cpu_ms(children)));
    save("elapsed_ns", now_ns()-start_ns);
    save("peak_self_rss_kib", self.ru_maxrss);
    save("peak_child_rss_kib", children.ru_maxrss);
    save("lookahead_frames", profile.lookahead);
    save("camera_frames", pose.frames + capture_drops);
    save("camera_queue_drops", capture_drops);
    save("camera_queue_peak", capture_peak);
    save("camera_sequence_missing", sequence_missing);
    save("camera_startup_frames", startup_frames);
    save("pose_queue_peak", pose.peak_frames);
    save("render_queue_peak", render.peak);
    save("submitted_frames", render.submitted);
    save("invalid_frames", render.invalid);
    save("dropped_frames", render.dropped);
    save("imu_samples", pose.imu);
    save("imu_gaps_at_or_above_10ms", pose.gaps);
    save("imu_invalid", pose.invalid_imu);
    save("imu_missing_ids", pose.missing_imu);
    save("imu_native_queue_peak", imu_peak);
    save("imu_dispatch_ns", imu_pose_ns);
    save("decode_wall_ns", decode_ns);
    if (json_object_to_file_ext((out/"metrics.json").c_str(), obj, JSON_C_TO_STRING_PRETTY) != 0)
        throw std::runtime_error("Cannot write metrics.json");
}

}  // namespace xyz
