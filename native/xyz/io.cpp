#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif

#include "io.hpp"

#include <openssl/evp.h>

#include <arpa/inet.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <system_error>
#include <thread>

extern char **environ;

namespace xyz {
namespace {

[[noreturn]] void fail_system(const std::string &message, int code = errno) {
    throw std::system_error(code, std::generic_category(), message);
}

class Descriptor {
public:
    explicit Descriptor(int value = -1) : value_(value) {}
    Descriptor(const Descriptor &) = delete;
    Descriptor &operator=(const Descriptor &) = delete;
    ~Descriptor() { if (value_ >= 0) ::close(value_); }
    int get() const { return value_; }
    int release() { const int value = value_; value_ = -1; return value; }
private:
    int value_;
};

Record csv_row(const std::string &line) {
    Record result;
    std::string token;
    bool quoted = false;
    for (std::size_t i = 0; i < line.size(); ++i) {
        const char c = line[i];
        if (c == '"') {
            if (quoted && i+1 < line.size() && line[i+1] == '"') {
                token += c;
                ++i;
            } else {
                quoted = !quoted;
            }
        } else if (c == ',' && !quoted) {
            result.push_back(std::move(token));
            token.clear();
        } else if (c != '\r' || i+1 != line.size()) {
            token += c;
        }
    }
    if (quoted)
        throw std::runtime_error("Unclosed quoted CSV field");
    result.push_back(std::move(token));
    return result;
}

class Csv {
public:
    explicit Csv(const fs::path &file) : input_(file) {
        std::string header;
        if (!std::getline(input_, header))
            throw std::runtime_error("Missing CSV header: " + file.string());
        labels_ = csv_row(header);
    }
    bool next() {
        std::string line;
        if (!std::getline(input_, line)) {
            if (!input_.eof())
                throw std::runtime_error("CSV read error");
            return false;
        }
        fields_ = csv_row(line);
        if (fields_.size() != labels_.size())
            throw std::runtime_error("CSV row length differs from header");
        return true;
    }
    bool has(const char *label) const {
        return std::find(labels_.begin(), labels_.end(), label) != labels_.end();
    }
    const std::string &get(const char *label) const {
        const auto position = std::find(labels_.begin(), labels_.end(), label);
        if (position == labels_.end())
            throw std::runtime_error(std::string("Missing CSV column: ") + label);
        return fields_[std::distance(labels_.begin(), position)];
    }
private:
    std::ifstream input_;
    Record labels_, fields_;
};

double csv_number(const std::string &value) {
    std::size_t end = 0;
    const auto parsed = std::stod(value, &end);
    if (end != value.size() || !std::isfinite(parsed))
        throw std::runtime_error("Invalid CSV number: " + value);
    return parsed;
}

json_object *item(json_object *array, std::size_t i, std::size_t count) {
    if (!json_object_is_type(array, json_type_array) || json_object_array_length(array) != count)
        throw std::runtime_error("Unexpected JSON array shape");
    return json_object_array_get_idx(array, i);
}

Mat3 mat3(json_object *array) {
    Mat3 result;
    for (int r = 0; r < 3; ++r)
        for (int c = 0; c < 3; ++c)
            result(r,c) = number(item(item(array, r, 3), c, 3));
    return result;
}

std::string string_field(json_object *obj, const char *key) {
    auto *value = field(obj, key);
    if (!json_object_is_type(value, json_type_string))
        throw std::runtime_error(std::string("Expected JSON string: ") + key);
    return json_object_get_string(value);
}

std::uint16_t port_number(const std::string &value) {
    const auto port = integer(value);
    if (port < 1 || port > 65535)
        throw std::runtime_error("Invalid UDP port");
    return htons(static_cast<std::uint16_t>(port));
}

sockaddr_in address(const std::string &ip, const std::string &port) {
    sockaddr_in result{};
    result.sin_family = AF_INET;
    result.sin_port = port_number(port);
    if (inet_pton(AF_INET, ip.c_str(), &result.sin_addr) != 1)
        throw std::runtime_error("Expected numeric IPv4 address: " + ip);
    return result;
}

}  // namespace

Json read_json(const fs::path &file) {
    Json parsed(json_object_from_file(file.c_str()), json_object_put);
    if (!parsed)
        throw std::runtime_error("Cannot parse JSON: " + file.string());
    return parsed;
}

json_object *field(json_object *obj, const char *key) {
    json_object *value = nullptr;
    if (!json_object_object_get_ex(obj, key, &value) || !value)
        throw std::runtime_error(std::string("Missing JSON field: ") + key);
    return value;
}

double number(json_object *obj) {
    if (!json_object_is_type(obj, json_type_double) && !json_object_is_type(obj, json_type_int))
        throw std::runtime_error("Expected numeric JSON value");
    const double result = json_object_get_double(obj);
    if (!std::isfinite(result))
        throw std::runtime_error("Expected finite JSON value");
    return result;
}

std::int64_t integer(const std::string &value) {
    std::size_t end = 0;
    const auto result = std::stoll(value, &end);
    if (end != value.size())
        throw std::runtime_error("Invalid integer: " + value);
    return result;
}

namespace {

std::string read_text(const fs::path &file) {
    std::ifstream input(file, std::ios::binary);
    if (!input)
        throw std::runtime_error("Cannot open " + file.string());
    std::ostringstream bytes;
    bytes << input.rdbuf();
    if (!bytes)
        throw std::runtime_error("Cannot read " + file.string());
    return bytes.str();
}

std::string sha256(const std::string &bytes) {
    std::array<unsigned char, 32> digest{};
    std::size_t length = digest.size();
    if (EVP_Q_digest(nullptr, "SHA256", nullptr, bytes.data(), bytes.size(), digest.data(), &length) != 1 ||
        length != digest.size())
        throw std::runtime_error("OpenSSL SHA256 failed");
    std::ostringstream hex;
    hex << std::hex << std::setfill('0');
    for (const auto byte : digest)
        hex << std::setw(2) << static_cast<unsigned int>(byte);
    return hex.str();
}

std::string c01_intrinsics(const fs::path &directory, const std::string &expected_manifest) {
    const auto data = read_text(directory/"SHA256SUMS");
    if (sha256(data) != expected_manifest)
        throw std::runtime_error("C01 manifest digest mismatch");
    std::istringstream manifest(data);
    std::string digest, name, intrinsics;
    // The pinned manifest contains five flat filenames. Verify the exact bytes
    // subsequently used to parse intrinsics, along with the other sealed members.
    while (manifest >> digest >> name) {
        const auto member = read_text(directory/name);
        if (sha256(member) != digest)
            throw std::runtime_error("C01 checksum mismatch: " + name);
        if (name == "intrinsics.json")
            intrinsics = member;
    }
    if (intrinsics.empty())
        throw std::runtime_error("Missing sealed C01 intrinsics");
    return intrinsics;
}

}  // namespace

Profile read_profile(const fs::path &file, const fs::path &c01) {
    const auto config = read_json(file);
    auto *obj = config.get();
    if (string_field(obj, "c02_validation") != "FAIL" ||
        string_field(obj, "offset_convention") != "t_camera = t_imu + offset" ||
        number(field(obj, "fps")) != fps ||
        number(item(field(obj, "image_size"), 0, 2)) != width ||
        number(item(field(obj, "image_size"), 1, 2)) != height)
        throw std::runtime_error("Expected the experimental 960x540 XYZ demo profile");

    constexpr char accepted[] = "08e19081a14d79c163b6ec89228cc6ff90f161ff9b02ed99dda12e799c432c5f";
    if (string_field(obj, "c01_manifest_sha256") != accepted)
        throw std::runtime_error("Profile does not name the accepted C01 seal");
    Profile profile{};
    const double offset = number(field(obj, "offset_ns"));
    const double lookahead = number(field(obj, "lookahead"));
    profile.strength = number(field(obj, "strength"));
    profile.zoom = number(field(obj, "zoom"));
    if (std::trunc(offset) != offset || std::abs(offset) > 200'000'000 ||
        std::trunc(lookahead) != lookahead || lookahead < 0 || lookahead >= frame_capacity ||
        profile.zoom < 1 || profile.strength < 0 || profile.strength > 1)
        throw std::runtime_error("Invalid XYZ offset, crop or smoother settings");
    profile.offset_ns = static_cast<Ns>(offset);
    profile.lookahead = static_cast<std::size_t>(lookahead);
    profile.camera_from_imu = mat3(field(obj, "R_CI"));
    const auto &r = profile.camera_from_imu;
    if (cv::norm(r.t()*r-Mat3::eye(), cv::NORM_INF) > 1e-6 || std::abs(cv::determinant(r)-1) > 1e-6)
        throw std::runtime_error("R_CI must be a proper rotation");

    const auto sealed_bytes = c01_intrinsics(c01, accepted);
    const Json sealed(json_tokener_parse(sealed_bytes.c_str()), json_object_put);
    if (!sealed)
        throw std::runtime_error("Cannot parse sealed C01 intrinsics");
    if (string_field(sealed.get(), "c01_intrinsics_validation") != "PASS")
        throw std::runtime_error("Expected C01 PASS");
    profile.intrinsics = mat3(field(sealed.get(), "K"));
    for (int i = 0; i < 5; ++i)
        profile.distortion[i] = number(item(field(sealed.get(), "D"), i, 5));
    return profile;
}

ReplayInput read_replay(const fs::path &frames_file, const fs::path &imu_file, const fs::path &capture_file) {
    ReplayInput result;
    const auto capture = read_json(capture_file);
    auto *bias = field(field(capture.get(), "bias"), "gyro_bias_rad_s");
    for (int i = 0; i < 3; ++i)
        result.bias[i] = number(item(bias, i, 3));

    Csv frames(frames_file);
    while (frames.next()) {
        const auto &status = frames.get("status");
        if (status != "queued" && status != "drop_newest")
            throw std::runtime_error("Unknown camera status: " + status);
        const auto id = integer(frames.get("frame_id"));
        const auto sensor = integer(frames.get("sensor_ns"));
        const auto observed = integer(frames.get("observed_ns"));
        if (id < 0 || sensor < 0 || observed < sensor || (!result.frames.empty() &&
            (id <= result.frames.back().id || sensor <= result.frames.back().sensor_ns ||
             observed <= result.frames.back().observed_ns)))
            throw std::runtime_error("Invalid camera ledger ordering or capture clocks");
        result.frames.push_back({id, sensor, observed, status == "queued",
                                 status == "queued" ? "" : "camera_ingress_full"});
    }

    Csv imu(imu_file);
    Ns previous_ready = -1;
    std::int64_t previous_id = -1;
    while (imu.next()) {
        const auto &status = imu.get("status");
        if (status == "drop_newest")
            continue;  // A subsequent source ID hole splits support.
        if (status != "queued" && status != "invalid")
            throw std::runtime_error("Unknown IMU status: " + status);
        const auto id = integer(imu.get("sample_id"));
        const auto ready = integer(imu.get("ready_ns"));
        const auto read_begin = integer(imu.get("read_start_ns"));
        const auto available = integer(imu.get("read_complete_ns"));
        bool valid = status == "queued";
        if (imu.has("gx_raw")) {
            for (const auto *key : {"gx_raw", "gy_raw", "gz_raw"}) {
                const auto value = integer(imu.get(key));
                valid &= value > -32768 && value < 32767;
            }
        }
        if (id <= previous_id || ready <= previous_ready || read_begin < ready || available < read_begin ||
            (!result.imu.empty() && available < result.imu.back().available_ns))
            throw std::runtime_error("Invalid IMU ledger ordering or burst clocks");
        result.imu.push_back({id, ready, available,
            {csv_number(imu.get("gx_rad_s")), csv_number(imu.get("gy_rad_s")), csv_number(imu.get("gz_rad_s"))}, valid});
        previous_id = id;
        previous_ready = ready;
    }
    if (result.frames.empty() || result.imu.empty())
        throw std::runtime_error("Replay requires nonempty camera and IMU ledgers");
    return result;
}

std::string option(const Arguments &args, const char *name, const std::string &fallback) {
    const auto it = args.find(name);
    return it == args.end() ? fallback : it->second;
}

fs::path new_output(const Arguments &args) {
    const auto out = option(args, "output");
    if (out.empty() || !fs::create_directory(out))
        throw std::runtime_error("Output directory must be new and its parent must exist");
    return fs::absolute(out);
}

std::ofstream output_file(const fs::path &file, bool binary) {
    std::ofstream result;
    result.exceptions(std::ios::badbit | std::ios::failbit);
    result.open(file, binary ? std::ios::out | std::ios::binary : std::ios::out);
    return result;
}

Pipe::Pipe(const std::vector<std::string> &command, Direction direction, const fs::path &log,
           const fs::path &stdout_file)
    : command_(command.at(0)) {
    int fds[2] = {-1, -1};
    if (pipe2(fds, O_CLOEXEC) < 0)
        fail_system("pipe2");
    Descriptor read_end(fds[0]), write_end(fds[1]);
    posix_spawn_file_actions_t actions;
    if (const int result = posix_spawn_file_actions_init(&actions))
        fail_system("posix_spawn_file_actions_init", result);
    const auto check = [&](int result) {
        if (result) {
            posix_spawn_file_actions_destroy(&actions);
            fail_system("spawn " + command_, result);
        }
    };
    if (log != "/dev/stderr")
        check(posix_spawn_file_actions_addopen(&actions, STDERR_FILENO, log.c_str(), O_WRONLY | O_CREAT | O_TRUNC, 0600));
    if (direction == Direction::write)
        check(posix_spawn_file_actions_adddup2(&actions, read_end.get(), STDIN_FILENO));
    else
        check(posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0));
    if (direction == Direction::read)
        check(posix_spawn_file_actions_adddup2(&actions, write_end.get(), STDOUT_FILENO));
    else if (!stdout_file.empty() && stdout_file != "/dev/stdout")
        check(posix_spawn_file_actions_addopen(&actions, STDOUT_FILENO, stdout_file.c_str(),
                                              O_WRONLY | O_CREAT | O_TRUNC, 0600));
    std::vector<char *> argv;
    for (const auto &arg : command)
        argv.push_back(const_cast<char *>(arg.c_str()));
    argv.push_back(nullptr);
    const int result = posix_spawnp(&pid_, argv.front(), &actions, nullptr, argv.data(), environ);
    posix_spawn_file_actions_destroy(&actions);
    if (result)
        fail_system("spawn " + command_, result);
    fd_ = direction == Direction::read ? read_end.release() : write_end.release();
    if (fcntl(fd_, F_SETFL, O_NONBLOCK) < 0) {
        const int error = errno;
        close_fd();
        kill(pid_, SIGKILL);
        while (waitpid(pid_, nullptr, 0) < 0 && errno == EINTR) {}
        fail_system("fcntl pipe", error);
    }
}

void Pipe::close_fd() {
    if (fd_ >= 0) {
        ::close(fd_);
        fd_ = -1;
    }
}

Pipe::~Pipe() {
    close_fd();
    if (pid_ > 0) {
        kill(pid_, SIGKILL);
        while (waitpid(pid_, nullptr, 0) < 0 && errno == EINTR) {}
    }
}

bool Pipe::read(std::uint8_t *data, std::size_t bytes) {
    const auto deadline = now_ns() + 10'000'000'000;
    std::size_t done = 0;
    while (done < bytes) {
        pollfd item{fd_, POLLIN, 0};
        const int ready = poll(&item, 1, 100);
        if (ready < 0 && errno != EINTR)
            fail_system("poll decoder");
        if (now_ns() > deadline)
            throw std::runtime_error(command_ + " stalled while reading");
        if (ready <= 0)
            continue;
        const auto count = ::read(fd_, data+done, bytes-done);
        if (count == 0) {
            if (done != 0)
                throw std::runtime_error(command_ + " ended with a partial record");
            return false;
        }
        if (count > 0)
            done += count;
        else if (errno != EINTR && errno != EAGAIN)
            fail_system("read child");
    }
    return true;
}

void Pipe::write(const std::uint8_t *data, std::size_t bytes) {
    const auto deadline = now_ns() + 5'000'000'000;
    std::size_t done = 0;
    while (done < bytes) {
        pollfd item{fd_, POLLOUT, 0};
        const int ready = poll(&item, 1, 100);
        if (ready < 0 && errno != EINTR)
            fail_system("poll encoder");
        if (now_ns() > deadline)
            throw std::runtime_error(command_ + " stalled while submitting a frame");
        if (ready <= 0)
            continue;
        const auto count = ::write(fd_, data+done, bytes-done);
        if (count > 0)
            done += count;
        else if (count < 0 && errno != EINTR && errno != EAGAIN)
            fail_system("write child");
    }
}

void Pipe::finish() {
    close_fd();
    const auto deadline = now_ns() + 15'000'000'000;
    while (pid_ > 0) {
        int status = 0;
        const auto result = waitpid(pid_, &status, WNOHANG);
        if (result == pid_) {
            pid_ = -1;
            if (!WIFEXITED(status) || WEXITSTATUS(status) != 0)
                throw std::runtime_error(command_ + " failed (wait status " + std::to_string(status) + ")");
            return;
        }
        if (result < 0 && errno != EINTR)
            fail_system("waitpid " + command_);
        if (now_ns() > deadline)
            throw std::runtime_error(command_ + " did not exit after closing the pipe");
        std::this_thread::sleep_for(std::chrono::milliseconds(5));
    }
}

std::vector<std::string> decoder_command(const fs::path &video) {
    return {"ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror", "-threads", "2",
            "-i", fs::absolute(video).string(), "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
            "-filter_threads", "2", "-threads", "2", "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"};
}

std::vector<std::string> encoder_command(int output_width, bool hardware, const fs::path &target,
                                         const std::string &destination_url) {
    std::vector<std::string> args{"ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-loglevel", "verbose", "-n",
        "-stats_period", "0.5", "-progress", "pipe:1",
        "-f", "rawvideo", "-pixel_format", "yuv420p", "-video_size", std::to_string(output_width) + "x540",
        "-framerate", "30", "-i", "pipe:0", "-an", "-c:v", hardware ? "h264_v4l2m2m" : "libx264"};
    if (hardware)
        args.insert(args.end(), {"-num_output_buffers", "8", "-num_capture_buffers", "8",
                                "-b:v", std::to_string(2'000'000 * (output_width / width))});
    else
        args.insert(args.end(), {"-threads", "2", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "20"});
    args.insert(args.end(), {"-pix_fmt", "yuv420p", "-g", "30", "-bf", "0", "-map", "0:v:0"});
    if (destination_url.empty()) {
        args.insert(args.end(), {"-movflags", "+faststart", target.string()});
    } else {
        if (target.string().find_first_of("|[]\\'") != std::string::npos)
            throw std::runtime_error("UDP tee output path contains FFmpeg tee metacharacters");
        const std::string mux = "[f=mpegts:flush_packets=1:max_delay=0:mpegts_flags=+resend_headers]";
        args.insert(args.end(), {"-f", "tee", mux+destination_url+"|"+mux+target.string()});
    }
    return args;
}

void receive(const Arguments &args) {
    const auto bind_addr = address(option(args, "bind-ip", "127.0.0.1"), option(args, "port", "5610"));
    const auto source = address(option(args, "source-ip", "127.0.0.1"), "1");
    const auto preview_port = option(args, "preview-port");
    const auto preview = address("127.0.0.1", preview_port.empty() ? "1" : preview_port);
    if (!preview_port.empty() && preview.sin_port == bind_addr.sin_port &&
        (bind_addr.sin_addr.s_addr == preview.sin_addr.s_addr || bind_addr.sin_addr.s_addr == INADDR_ANY))
        throw std::runtime_error("Preview would loop back into the receiver");
    const auto startup = integer(option(args, "startup-ms", "30000"));
    const auto idle = integer(option(args, "idle-ms", "1500"));
    if (startup < 1 || idle < 1 || startup > 300'000 || idle > 60'000)
        throw std::runtime_error("UDP deadlines out of range");

    Descriptor udp(socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0));
    if (udp.get() < 0)
        fail_system("socket");
    const int buffer_bytes = 4*1024*1024;
    if (setsockopt(udp.get(), SOL_SOCKET, SO_RCVBUF, &buffer_bytes, sizeof(buffer_bytes)) < 0 ||
        bind(udp.get(), reinterpret_cast<const sockaddr *>(&bind_addr), sizeof(bind_addr)) < 0)
        fail_system("bind UDP");
    auto out = new_output(args);
    auto ts = output_file(out / "received.ts", true);
    auto ledger = output_file(out / "datagrams.csv");
    ledger << "index,receive_ns,bytes\n";
    std::cout << "READY " << option(args, "bind-ip", "127.0.0.1") << ':' << ntohs(bind_addr.sin_port) << std::endl;

    const auto started = now_ns();
    Ns first = 0, last = 0;
    std::size_t packets = 0, bytes = 0, filtered = 0, preview_errors = 0;
    std::array<char, 65536> data{};
    while (!stopping() && (last ? now_ns()-last < idle*1'000'000 : now_ns()-started < startup*1'000'000)) {
        pollfd item{udp.get(), POLLIN, 0};
        const int available = poll(&item, 1, 50);
        if (available < 0 && errno != EINTR)
            fail_system("poll receiver");
        if (available <= 0)
            continue;
        sockaddr_in remote{};
        socklen_t length = sizeof(remote);
        const auto got = recvfrom(udp.get(), data.data(), data.size(), MSG_DONTWAIT,
                                  reinterpret_cast<sockaddr *>(&remote), &length);
        const auto observed = now_ns();
        if (got < 0) {
            if (errno == EINTR || errno == EAGAIN)
                continue;
            fail_system("recvfrom");
        }
        if (remote.sin_addr.s_addr != source.sin_addr.s_addr) {
            ++filtered;
            continue;
        }
        if (got == 0)
            continue;
        if (!first)
            first = observed;
        last = observed;
        ts.write(data.data(), got);
        ledger << packets++ << ',' << observed << ',' << got << '\n';
        bytes += got;
        if (!preview_port.empty() && sendto(udp.get(), data.data(), got, MSG_DONTWAIT,
                 reinterpret_cast<const sockaddr *>(&preview), sizeof(preview)) != got)
            ++preview_errors;
    }
    ts.close();
    ledger.close();
    auto metrics = output_file(out / "metrics.json");
    metrics << "{\"datagrams\":" << packets << ",\"bytes\":" << bytes << ",\"filtered\":" << filtered
            << ",\"preview_errors\":" << preview_errors << ",\"first_receive_ns\":" << first
            << ",\"last_receive_ns\":" << last << "}\n";
    if (!packets)
        throw std::runtime_error("No UDP packets received from the configured source");
}

}  // namespace xyz
