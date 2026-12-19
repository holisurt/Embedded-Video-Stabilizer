#pragma once

#include "pose.hpp"

#include <json-c/json.h>
#include <sys/types.h>

#include <filesystem>
#include <fstream>
#include <map>
#include <memory>
#include <vector>

namespace xyz {

namespace fs = std::filesystem;
using Json = std::unique_ptr<json_object, decltype(&json_object_put)>;
using Arguments = std::map<std::string, std::string>;
using Record = std::vector<std::string>;

struct CameraRecord {
    std::int64_t id;
    Ns sensor_ns, observed_ns;
    bool queued;
    std::string reason;
};

struct ReplayInput {
    std::vector<CameraRecord> frames;
    std::vector<Sample> imu;
    Vec3 bias;
};

Json read_json(const fs::path &file);
json_object *field(json_object *obj, const char *key);
std::int64_t integer(const std::string &value);
double number(json_object *obj);
Profile read_profile(const fs::path &profile, const fs::path &c01);
ReplayInput read_replay(const fs::path &frames, const fs::path &imu, const fs::path &capture);
std::string option(const Arguments &args, const char *name, const std::string &fallback = {});
fs::path new_output(const Arguments &args);
std::ofstream output_file(const fs::path &file, bool binary = false);
bool stopping();

class Pipe {
public:
    enum class Direction { read, write };
    Pipe(const std::vector<std::string> &command, Direction direction, const fs::path &log,
         const fs::path &stdout_file = {});
    Pipe(const Pipe &) = delete;
    Pipe &operator=(const Pipe &) = delete;
    ~Pipe();
    bool read(std::uint8_t *data, std::size_t bytes);
    void write(const std::uint8_t *data, std::size_t bytes);
    void finish();

private:
    void close_fd();
    pid_t pid_ = -1;
    int fd_ = -1;
    std::string command_;
};

std::vector<std::string> decoder_command(const fs::path &video);
std::vector<std::string> encoder_command(int output_width, bool hardware, const fs::path &target,
                                         const std::string &destination_url = {});
void receive(const Arguments &args);

}  // namespace xyz
