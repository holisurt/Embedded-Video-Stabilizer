#include "render.hpp"
#include "imu_worker.h"

#include <libcamera/control_ids.h>
#include <libcamera/formats.h>
#include <libcamera/libcamera.h>
#include <libcamera/property_ids.h>

#include <arpa/inet.h>
#include <sys/mman.h>
#include <unistd.h>

#include <array>
#include <chrono>
#include <cmath>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <system_error>

namespace xyz {
namespace {

constexpr int gyro_capacity = 1024;
constexpr int stationary_samples = 200;
constexpr double gyro_rad_s_per_lsb = 3.14159265358979323846 / (180 * 65.5);

class Imu {
public:
    explicit Imu(const fs::path &out) : log_(output_file(out/"imu.csv")) {
        log_ << "sample_id,ready_ns,read_start_ns,read_complete_ns,ax_raw,ay_raw,az_raw,temperature_raw,"
                "gx_raw,gy_raw,gz_raw,gx_rad_s,gy_rad_s,gz_rad_s,status\n" << std::setprecision(17);
        char error[512]{};
        handle_.reset(evs_imu_open(1, 0x68, gyro_capacity, 0, error, sizeof(error)));
        if (!handle_)
            throw std::runtime_error(error);
    }

    bool read(Sample &sample, unsigned timeout_ms) {
        char error[512]{};
        const int status = evs_imu_read(handle_.get(), &raw_, timeout_ms, error, sizeof(error));
        if (status == 0)
            return false;
        if (status != 1)
            throw std::runtime_error(status == 2 ? "IMU stopped unexpectedly" : error);
        if (raw_.ready_ns > raw_.read_start_ns || raw_.read_start_ns > raw_.read_complete_ns)
            throw std::runtime_error("Invalid native IMU read timestamps");
        sample = {static_cast<std::int64_t>(raw_.id), static_cast<Ns>(raw_.ready_ns),
                  static_cast<Ns>(raw_.read_complete_ns), {}, true};
        log_ << raw_.id << ',' << raw_.ready_ns << ',' << raw_.read_start_ns << ',' << raw_.read_complete_ns;
        for (const auto count : raw_.raw)
            log_ << ',' << count;
        for (int i = 0; i < 3; ++i) {
            const int count = raw_.raw[i+4];
            sample.rate_rad_s[i] = count * gyro_rad_s_per_lsb;
            sample.valid &= count != -32768 && count != 32767;
            log_ << ',' << sample.rate_rad_s[i];
        }
        log_ << (sample.valid ? ",queued\n" : ",invalid\n");
        return true;
    }

    Vec3 bias(const fs::path &out) {
        std::cout << "BIAS_STATIONARY" << std::endl;
        const auto warmup = now_ns() + 1'000'000'000;
        const auto deadline = warmup + 3'000'000'000;
        double accel_sum = 0, accel_square_sum = 0;
        Vec3 sum{}, square_sum{};
        Sample sample{}, last{};
        std::int64_t first_id = -1;
        int count = 0;
        while (count < stationary_samples && !stopping() && now_ns() < deadline) {
            if (!read(sample, 20) || now_ns() < warmup)
                continue;
            if (count && (sample.id != last.id+1 || sample.ready_ns <= last.ready_ns ||
                          sample.ready_ns-last.ready_ns >= imu_gap_ns))
                throw std::runtime_error("Loss or unsupported interval in stationary bias window");
            if (!count)
                first_id = sample.id;
            last = sample;
            const double accel = cv::norm(Vec3{double(raw_.raw[0]), double(raw_.raw[1]), double(raw_.raw[2])})/16384;
            accel_sum += accel;
            accel_square_sum += accel*accel;
            sum += sample.rate_rad_s;
            square_sum += sample.rate_rad_s.mul(sample.rate_rad_s);
            ++count;
        }
        if (count != stationary_samples)
            throw std::runtime_error("Incomplete stationary startup bias window");
        const auto stddev = [count](double first, double second) {
            return std::sqrt(std::max(0.0, second/count - (first/count)*(first/count)));
        };
        const auto mean = sum * (1.0/count);
        if (accel_sum/count < 0.65 || accel_sum/count > 1.35 ||
            stddev(accel_sum, accel_square_sum) > 0.08 || cv::norm(mean) > 0.35)
            throw std::runtime_error("Startup data fail stationarity bounds");
        for (int i = 0; i < 3; ++i)
            if (stddev(sum[i], square_sum[i]) > 0.015)
                throw std::runtime_error("Stationary segment exceeds gyro noise threshold");
        auto file = output_file(out/"bias.json");
        file << std::setprecision(17) << "{\"gyro_bias_rad_s\":[" << mean[0] << ',' << mean[1]
             << ',' << mean[2] << "],\"first_sample_id\":" << first_id << ",\"last_sample_id\":" << last.id << "}\n";
        return mean;
    }

    std::size_t peak() const { return evs_imu_peak(handle_.get()); }

private:
    std::ofstream log_;
    std::unique_ptr<evs_imu, decltype(&evs_imu_close)> handle_{nullptr, evs_imu_close};
    evs_imu_sample raw_{};
};

class Mapping {
public:
    explicit Mapping(const libcamera::FrameBuffer::Plane &plane) {
        const long page_size = sysconf(_SC_PAGESIZE);
        if (page_size <= 0)
            throw std::runtime_error("Cannot determine the DMA mapping page size");
        length_ = plane.length;
        offset_ = plane.offset % static_cast<unsigned long>(page_size);
        if (plane.offset == libcamera::FrameBuffer::Plane::kInvalidOffset ||
            plane.length < width*height*4)
            throw std::runtime_error("Invalid libcamera DMA plane layout");
        base_ = mmap(nullptr, offset_+length_, PROT_READ, MAP_SHARED, plane.fd.get(), plane.offset-offset_);
        if (base_ == MAP_FAILED)
            throw std::system_error(errno, std::generic_category(), "mmap camera plane");
    }
    Mapping(const Mapping &) = delete;
    ~Mapping() { munmap(base_, offset_+length_); }
    void *data() const { return static_cast<char *>(base_) + offset_; }
private:
    std::size_t length_, offset_;
    void *base_;
};

struct CaptureInfo {
    std::int64_t id;
    unsigned sequence;
    Ns sensor_ns, observed_ns, copy_ns;
    int exposure_us;
    bool dropped;
};

class Camera {
public:
    explicit Camera(int frames) : limit_(frames) { records_.reserve(frames); }

    void configure(const fs::path &out) {
        using namespace libcamera;
        if (manager_.start())
            throw std::runtime_error("Cannot start libcamera CameraManager");
        const auto cameras = manager_.cameras();
        if (cameras.size() != 1)
            throw std::runtime_error("Expected one available camera");
        camera_ = cameras.front();
        if (camera_->properties().get(properties::Model).value_or("") != "imx219")
            throw std::runtime_error("C01 requires the IMX219");
        if (camera_->acquire())
            throw std::runtime_error("Cannot acquire IMX219 (camera may be busy)");
        acquired_ = true;
        auto config = camera_->generateConfiguration({StreamRole::VideoRecording, StreamRole::Raw});
        if (!config)
            throw std::runtime_error("Cannot configure libcamera video and sensor streams");
        config->orientation = Orientation::Rotate0;
        config->sensorConfig = SensorConfiguration{};
        config->sensorConfig->outputSize = Size(1920, 1080);
        config->sensorConfig->bitDepth = 10;
        auto &main = config->at(0);
        main.size = Size(width, height);
        main.pixelFormat = formats::XRGB8888;
        main.bufferCount = 4;
        config->at(1).size = Size(1920, 1080);
        config->at(1).bufferCount = 4;
        if (config->validate() == CameraConfiguration::Invalid ||
            config->orientation != Orientation::Rotate0 || !config->sensorConfig ||
            config->sensorConfig->outputSize != Size(1920, 1080) || config->sensorConfig->bitDepth != 10 ||
            main.size != Size(width, height) || main.pixelFormat != formats::XRGB8888 ||
            main.stride != width*4 || main.frameSize != width*height*4 || camera_->configure(config.get()))
            throw std::runtime_error("Negotiated libcamera configuration differs from C01");

        auto log = output_file(out/"camera-configuration.txt");
        log << "camera=" << camera_->id() << "\nsensor=1920x1080/10-bit\norientation=" << config->orientation
            << "\nmain=" << main.toString() << "\nstride=" << main.stride << "\nframe_bytes=" << main.frameSize
            << "\nraw=" << config->at(1).toString() << "\nclock=CLOCK_BOOTTIME SensorTimestamp\n";
        const auto &controls = camera_->controls();
        for (const auto *control : {static_cast<const ControlId *>(&controls::FrameDurationLimits),
                                    static_cast<const ControlId *>(&controls::ExposureTimeMode),
                                    static_cast<const ControlId *>(&controls::ExposureTime),
                                    static_cast<const ControlId *>(&controls::AnalogueGainMode)})
            if (controls.find(control) == controls.end())
                throw std::runtime_error("Missing required camera control " + control->name());

        stream_ = main.stream();
        auto *raw = config->at(1).stream();
        allocator_ = std::make_unique<FrameBufferAllocator>(camera_);
        if (allocator_->allocate(stream_) < 0 || allocator_->allocate(raw) < 0)
            throw std::runtime_error("libcamera DMA buffer allocation failed");
        const auto &main_buffers = allocator_->buffers(stream_);
        const auto &raw_buffers = allocator_->buffers(raw);
        if (main_buffers.size() < 4 || raw_buffers.size() < 4)
            throw std::runtime_error("Expected four libcamera buffers per stream");
        for (std::size_t i = 0; i < 4; ++i) {
            const auto &buffer = main_buffers[i];
            if (buffer->planes().size() != 1)
                throw std::runtime_error("Expected one packed BGRX camera plane");
            mappings_.push_back(std::make_unique<Mapping>(buffer->planes().front()));
            auto request = camera_->createRequest(i);
            if (!request || request->addBuffer(stream_, buffer.get()) ||
                request->addBuffer(raw, raw_buffers[i].get()))
                throw std::runtime_error("Cannot attach libcamera buffers to a request");
            requests_.push_back(std::move(request));
        }
        camera_->requestCompleted.connect(this, &Camera::completed);
    }

    void start() {
        using namespace libcamera;
        ControlList values(camera_->controls());
        constexpr std::array<std::int64_t, 2> period{33333, 33333};
        values.set(controls::FrameDurationLimits, period);
        values.set(controls::ExposureTimeMode, controls::ExposureTimeModeManual);
        values.set(controls::ExposureTime, 9000);
        values.set(controls::AnalogueGainMode, controls::AnalogueGainModeAuto);
        if (camera_->start(&values))
            throw std::runtime_error("Cannot start libcamera capture");
        running_ = true;
        for (const auto &request : requests_)
            if (camera_->queueRequest(request.get()))
                throw std::runtime_error("Cannot queue initial libcamera capture request");
    }

    void stop() {
        if (running_) {
            {
                std::lock_guard lock(mutex_);
                exiting_ = true;
            }
            if (camera_->stop())
                std::cerr << "libcamera stop returned an error\n";
            running_ = false;
        }
    }

    ~Camera() {
        stop();
        if (acquired_) {
            camera_->requestCompleted.disconnect(this);
            requests_.clear();
            mappings_.clear();
            allocator_.reset();
            camera_->release();
        }
    }

    std::optional<Frame> next(bool &finished) {
        std::unique_lock lock(mutex_);
        changed_.wait_for(lock, std::chrono::milliseconds(5), [this] {
            return !queue_.empty() || records_.size() == limit_ || failure_;
        });
        if (failure_)
            std::rethrow_exception(failure_);
        finished = queue_.empty() && records_.size() == limit_;
        if (queue_.empty())
            return {};
        auto result = std::move(queue_.front());
        queue_.pop_front();
        result.input_queue_ns = now_ns()-result.arrival_ns;
        return result;
    }

    void write_ledger(const fs::path &out) const {
        auto csv = output_file(out/"camera.csv");
        csv << "frame_id,sequence,sensor_ns,observed_ns,copy_ns,exposure_us,status\n";
        for (const auto &r : records_)
            csv << r.id << ',' << r.sequence << ',' << r.sensor_ns << ',' << r.observed_ns << ','
                << r.copy_ns << ',' << r.exposure_us << ',' << (r.dropped ? "drop_newest" : "queued") << '\n';
    }
    std::size_t drops() const { return drops_; }
    std::size_t peak() const { return peak_; }
    std::size_t missed() const { return missed_; }
    std::size_t startup_frames() const { return startup_frames_; }

private:
    void completed(libcamera::Request *request) {
        using namespace libcamera;
        if (request->status() == Request::RequestCancelled)
            return;
        try {
            const Ns observed = now_ns();
            std::lock_guard lock(mutex_);
            if (exiting_ || failure_ || records_.size() == limit_)
                return;
            const auto *buffer = request->findBuffer(stream_);
            if (!buffer)
                throw std::runtime_error("Libcamera request has no main buffer");
            const auto status = buffer->metadata().status;
            if (status == FrameMetadata::FrameStartup && records_.empty()) {
                ++startup_frames_;
                requeue(request);
                return;
            }
            if (status != FrameMetadata::FrameSuccess)
                throw std::runtime_error("Unsuccessful libcamera frame status " + std::to_string(status));
            const auto &metadata = request->metadata();
            const auto timestamp = metadata.get(controls::SensorTimestamp);
            const auto exposure = metadata.get(controls::ExposureTime);
            const auto crop = metadata.get(controls::ScalerCrop);
            const auto sequence = buffer->metadata().sequence;
            if (!timestamp || *timestamp < 0 || *timestamp > observed || !crop ||
                *crop != Rectangle(688, 700, 1920, 1080) || !exposure || *exposure < 8000 || *exposure > 10000)
                throw std::runtime_error("Camera metadata differs from the C01 scaler crop or fixed-shutter profile: " +
                    (crop ? crop->toString() : "missing crop") + ", exposure " +
                    (exposure ? std::to_string(*exposure) : "missing"));
            if (!records_.empty()) {
                if (*timestamp <= records_.back().sensor_ns || sequence <= records_.back().sequence)
                    throw std::runtime_error("Nonmonotonic libcamera source time or sequence");
                missed_ += sequence-records_.back().sequence-1;
            }
            Frame frame;
            frame.id = records_.size();
            frame.sensor_ns = *timestamp;
            frame.observed_ns = observed;
            const bool drop = queue_.size() == frame_capacity;
            const Ns copy_start = now_ns();
            if (!drop) {
                const cv::Mat mapped(size, CV_8UC4, mappings_.at(request->cookie())->data(), width*4);
                frame.rectified = mapped.clone();
                frame.arrival_ns = now_ns();
                queue_.push_back(std::move(frame));
                peak_ = std::max(peak_, queue_.size());
            }
            records_.push_back({static_cast<std::int64_t>(records_.size()), sequence, *timestamp, observed,
                                drop ? 0 : now_ns()-copy_start, *exposure, drop});
            drops_ += drop;
            changed_.notify_one();
            if (records_.size() < limit_)
                requeue(request);
        } catch (...) {
            std::lock_guard lock(mutex_);
            failure_ = std::current_exception();
            changed_.notify_one();
        }
    }

    void requeue(libcamera::Request *request) {
        request->reuse(libcamera::Request::ReuseBuffers);
        if (camera_->queueRequest(request))
            throw std::runtime_error("Cannot requeue libcamera buffer");
    }

    const std::size_t limit_;
    libcamera::CameraManager manager_;
    std::shared_ptr<libcamera::Camera> camera_;
    std::unique_ptr<libcamera::FrameBufferAllocator> allocator_;
    libcamera::Stream *stream_ = nullptr;
    std::vector<std::unique_ptr<Mapping>> mappings_;
    std::vector<std::unique_ptr<libcamera::Request>> requests_;
    std::mutex mutex_;
    std::condition_variable changed_;
    std::deque<Frame> queue_;
    std::vector<CaptureInfo> records_;
    std::exception_ptr failure_;
    std::size_t drops_ = 0, peak_ = 0, missed_ = 0, startup_frames_ = 0;
    bool acquired_ = false, running_ = false, exiting_ = false;
};

std::string ipv4(const Arguments &args, const char *key) {
    in_addr parsed{};
    const auto ip = args.at(key);
    if (inet_pton(AF_INET, ip.c_str(), &parsed) != 1)
        throw std::runtime_error(std::string("Expected IPv4 address --") + key);
    return ip;
}

}  // namespace

void send(const Arguments &args, const Profile &profile, RenderConfig config) {
    const auto seconds = integer(option(args, "seconds", "14"));
    const auto port = integer(option(args, "port", "5610"));
    if (seconds < 1 || seconds > 120 || port < 1 || port > 65535)
        throw std::runtime_error("Expected 1–120 seconds and a valid UDP port");
    config.udp = "udp://" + ipv4(args, "destination-ip") + ':' + std::to_string(port) +
        "?localaddr=" + ipv4(args, "source-ip") + "&pkt_size=1316";
    Camera camera(static_cast<int>(seconds*fps));
    camera.configure(config.output);
    Rectifier rectifier(profile);
    RenderLane lane(config, rectifier);
    Imu imu(config.output);
    const Vec3 bias = imu.bias(config.output);
    PoseStream stream(profile, bias, [&](Decision decision) { lane.push(std::move(decision)); });
    Ns imu_pose_ns = 0;
    const auto ingest = [&](unsigned timeout_ms = 0) {
        for (int i = 0; i < 32; ++i) {
            Sample sample{};
            if (!imu.read(sample, i == 0 ? timeout_ms : 0))
                return;
            const auto begin = now_ns();
            stream.push_imu(sample);
            imu_pose_ns += now_ns()-begin;
        }
    };

    const Ns start = now_ns();
    try {
        camera.start();
        std::cout << "CAMERA_STARTED" << std::endl;
        auto deadline = now_ns()+3'000'000'000;
        bool finished = false;
        while (!finished && !stopping()) {
            ingest();
            auto frame = camera.next(finished);
            if (!frame) {
                if (now_ns() > deadline)
                    throw std::runtime_error("Libcamera stalled");
                continue;
            }
            deadline = now_ns()+3'000'000'000;
            const auto begin = now_ns();
            frame->rectified = rectifier.apply(frame->rectified);
            frame->rectify_ns = now_ns()-begin;
            stream.push_frame(std::move(*frame));
        }
        camera.stop();
        const auto tail_deadline = now_ns()+250'000'000;
        while (stream.waiting_for_imu() && now_ns() < tail_deadline)
            ingest(10);
    } catch (...) {
        camera.stop();
        camera.write_ledger(config.output);
        throw;
    }
    camera.write_ledger(config.output);
    stream.finish();
    lane.finish();
    write_metrics(config.output, profile, lane, stream, start, imu_pose_ns, 0,
                  camera.drops(), camera.peak(), imu.peak(), camera.missed(), camera.startup_frames());
    if (camera.drops() || camera.missed())
        throw std::runtime_error("Camera acquisitions were lost; see camera.csv and metrics.json");
}

}  // namespace xyz
