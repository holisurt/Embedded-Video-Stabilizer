#include "render.hpp"
#include "raw_crop.hpp"

#include <opencv2/core.hpp>
#include <signal.h>

#include <chrono>
#include <iostream>
#include <set>
#include <stdexcept>
#include <thread>

namespace xyz {
namespace {

volatile sig_atomic_t interrupted = 0;

void interrupt(int) {
    interrupted = 1;
}

void usage(std::ostream &out) {
    out << "xyz_stabilizer replay --video FILE --frames CSV --imu CSV --capture JSON --c01 DIR --profile JSON --output NEW_DIR\n"
           "  [--layout stabilized|paired] [--pace unpaced|realtime] [--backend cpu|gles|v3d]\n"
           "  [--encoder software|hardware] [--i420 opencv|libyuv] [--dump yes|no] [--stamp yes|no]\n"
           "xyz_stabilizer send --c01 DIR --profile JSON --output NEW_DIR --source-ip IP --destination-ip IP\n"
           "  [--port 5610] [--seconds 14] [--layout stabilized|paired] [--backend v3d|gles|cpu]\n"
           "  [--encoder hardware|software] [--i420 libyuv|opencv]\n"
           "xyz_stabilizer receive --output NEW_DIR [--bind-ip 127.0.0.1] [--source-ip 127.0.0.1]\n"
           "  [--port 5610] [--preview-port PORT] [--startup-ms 30000] [--idle-ms 1500]\n";
}

Arguments parse(int argc, char *argv[], const std::string &mode) {
    std::set<std::string> allowed{"output"};
    std::vector<std::string> required{"output"};
    if (mode == "receive") {
        allowed.insert({"bind-ip", "source-ip", "port", "preview-port", "startup-ms", "idle-ms"});
    } else if (mode == "replay" || mode == "send") {
        allowed.insert({"c01", "profile", "layout", "backend", "encoder", "i420", "dump", "stamp"});
        required.insert(required.end(), {"c01", "profile"});
        if (mode == "replay") {
            allowed.insert({"video", "frames", "imu", "capture", "pace"});
            required.insert(required.end(), {"video", "frames", "imu", "capture"});
        } else {
            allowed.insert({"source-ip", "destination-ip", "port", "seconds"});
            required.insert(required.end(), {"source-ip", "destination-ip"});
        }
    } else {
        throw std::runtime_error("Unknown command: " + mode);
    }
    Arguments result;
    for (int i = 2; i < argc; i += 2) {
        const std::string key = argv[i];
        if (i+1 >= argc || key.compare(0, 2, "--") || !allowed.count(key.substr(2)) ||
            !result.emplace(key.substr(2), argv[i+1]).second)
            throw std::runtime_error("Invalid or duplicate option: " + key);
    }
    for (const auto &key : required)
        if (!result.count(key) || result.at(key).empty())
            throw std::runtime_error("Required option --" + key);
    return result;
}

std::string choice(const Arguments &args, const char *name, const char *fallback,
                   std::initializer_list<std::string> values) {
    const auto value = option(args, name, fallback);
    for (const auto &allowed : values)
        if (value == allowed)
            return value;
    throw std::runtime_error(std::string("Invalid --") + name + ": " + value);
}

void replay(const Arguments &args, const Profile &profile, const RenderConfig &config) {
    const auto paced = choice(args, "pace", "unpaced", {"unpaced", "realtime"}) == "realtime";
    const std::string expected_video = "960,540,30/1\n";
    Pipe probe({"ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                "stream=width,height,avg_frame_rate", "-of", "csv=p=0", fs::absolute(args.at("video")).string()},
               Pipe::Direction::read, config.output/"probe.log");
    std::vector<std::uint8_t> video_info(expected_video.size());
    std::uint8_t extra = 0;
    if (!probe.read(video_info.data(), video_info.size()) ||
        std::string(video_info.begin(), video_info.end()) != expected_video || probe.read(&extra, 1))
        throw std::runtime_error("Replay video v:0 must be 960x540 at 30 FPS");
    probe.finish();
    const auto input = read_replay(args.at("frames"), args.at("imu"), args.at("capture"));
    Rectifier rectifier(profile);
    RenderLane lane(config, rectifier);
    Pipe decoder(decoder_command(args.at("video")), Pipe::Direction::read, config.output/"decoder.log");
    PoseStream stream(profile, input.bias, [&](Decision decision) { lane.push(std::move(decision)); });
    cv::Mat pixels(size, CV_8UC4);
    std::size_t imu_index = 0;
    Ns imu_pose_ns = 0, decode_ns = 0;
    const Ns start = now_ns();
    const auto source_start = input.frames.front().observed_ns;
    const auto wait_until = [&](Ns source_ns) {
        const auto delay = start + (source_ns - source_start) - now_ns();
        if (paced && delay > 0)
            std::this_thread::sleep_for(std::chrono::nanoseconds(delay));
    };
    const auto ingest = [&](Ns available_through) {
        while (imu_index < input.imu.size() && input.imu[imu_index].available_ns <= available_through) {
            const auto &sample = input.imu[imu_index++];
            wait_until(sample.available_ns);
            const auto begin = now_ns();
            stream.push_imu(sample);
            imu_pose_ns += now_ns()-begin;
        }
    };
    std::size_t dropped = 0;
    for (const auto &record : input.frames) {
        if (stopping())
            throw std::runtime_error("Replay interrupted");
        ingest(record.observed_ns);
        Frame frame;
        frame.id = record.id;
        frame.sensor_ns = record.sensor_ns;
        frame.observed_ns = record.observed_ns;
        if (!record.queued) {
            ++dropped;
            wait_until(record.observed_ns);
            frame.arrival_ns = now_ns();
            Decision decision;
            decision.frame = std::move(frame);
            decision.status = "dropped";
            decision.reason = record.reason;
            decision.phase = "stream";
            decision.ready_ns = now_ns();
            lane.push(std::move(decision));
            continue;
        }
        const Ns decode_start = now_ns();
        if (!decoder.read(pixels.data, pixels.total()*pixels.elemSize()))
            throw std::runtime_error("Video ended before the next queued camera frame");
        decode_ns += now_ns()-decode_start;
        wait_until(record.observed_ns);
        frame.arrival_ns = now_ns();
        frame.rectified = rectifier.apply(pixels);
        frame.rectify_ns = now_ns()-frame.arrival_ns;
        stream.push_frame(std::move(frame));
    }
    if (decoder.read(pixels.data, pixels.total()*pixels.elemSize()))
        throw std::runtime_error("Video contains more images than queued camera frames");
    decoder.finish();
    ingest(input.frames.back().observed_ns+250'000'000);
    stream.finish();
    lane.finish();
    write_metrics(config.output, profile, lane, stream, start, imu_pose_ns, decode_ns, dropped);
}

}  // namespace

bool stopping() { return interrupted != 0; }

#ifdef XYZ_WITH_CAMERA
void send(const Arguments &args, const Profile &profile, RenderConfig config);
#endif
}  // namespace xyz

int main(int argc, char *argv[]) {
    using namespace xyz;
    if (argc < 2 || std::string(argv[1]) == "--help" ||
        (argc == 3 && std::string(argv[2]) == "--help")) {
        usage(argc < 2 ? std::cerr : std::cout);
        return argc < 2 ? 2 : 0;
    }
    signal(SIGINT, interrupt);
    signal(SIGTERM, interrupt);
    signal(SIGPIPE, SIG_IGN);
    try {
        const std::string mode = argv[1];
        const auto args = parse(argc, argv, mode);
        if (mode == "receive") {
            receive(args);
            return 0;
        }
#ifndef XYZ_WITH_CAMERA
        if (mode == "send")
            throw std::runtime_error("This build lacks native camera support. Rebuild with XYZ_WITH_CAMERA=ON on Pi.");
#endif
        cv::setNumThreads(2);
        const auto profile = read_profile(args.at("profile"), args.at("c01"));
        const bool live = mode == "send";
        auto config = RenderConfig{
            new_output(args),
            choice(args, "backend", live ? "v3d" : "cpu", {"cpu", "gles", "v3d"}),
            choice(args, "encoder", live ? "hardware" : "software", {"software", "hardware"}) == "hardware",
            choice(args, "layout", "stabilized", {"stabilized", "paired"}) == "paired",
            choice(args, "dump", "no", {"yes", "no"}) == "yes",
            choice(args, "stamp", live ? "yes" : "no", {"yes", "no"}) == "yes",
            {},
            choice(args, "i420", live ? "libyuv" : "opencv", {"opencv", "libyuv"}),
            profile.zoom};
        fs::copy_file(args.at("profile"), config.output/"profile.json");
        auto settings = output_file(config.output/"settings.txt");
        for (int i = 1; i < argc; ++i)
            settings << argv[i] << '\n';
        settings << "warp=" << config.backend << "\nencoder=" << (config.hardware ? "h264_v4l2m2m" : "libx264")
                 << "\ni420=" << config.i420 << '\n';
        if (config.paired)
            settings << "paired_crop=" << paired_crop_x << ',' << paired_crop_y << ','
                     << paired_crop_width << ',' << paired_crop_height << '\n';
        settings.close();
        if (mode == "replay")
            replay(args, profile, config);
#ifdef XYZ_WITH_CAMERA
        else
            send(args, profile, config);
#endif
        std::cout << "Output " << config.output << '\n';
        return 0;
    } catch (const std::exception &error) {
        std::cerr << "xyz_stabilizer: " << error.what() << '\n';
        return 1;
    }
}
