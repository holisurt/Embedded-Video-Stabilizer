#include "warp.h"

#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
#include <limits>

namespace {
void require(bool condition, const char *message) {
    if (!condition) {
        std::fprintf(stderr, "%s\n", message);
        std::exit(1);
    }
}
}

int main() {
    char error[512]{};
    evs_warp *ctx = nullptr;
    require(evs_create(0, 4, 0, &ctx, error, sizeof(error)) == EVS_INVALID, "Invalid dimensions accepted");
    require(evs_create(8, 4, 0, nullptr, error, sizeof(error)) == EVS_INVALID, "Null handle accepted");
    require(evs_create(8, 4, -1, &ctx, error, sizeof(error)) == EVS_INVALID, "Unsupported renderer policy accepted");
    require(evs_create(1073741824, 4, 0, &ctx, error, sizeof(error)) == EVS_INVALID && !ctx,
            "Oversized frame or incomplete context cleanup");
    for (int repetition = 0; repetition < 2; ++repetition) {
        const int status = evs_create(8, 4, 0, &ctx, error, sizeof(error));
        require(status == EVS_OK, error);
        std::printf("GL renderer: %s\n", evs_renderer(ctx));
        constexpr int stride = 40;
        std::array<uint8_t, 4*stride> source{}, output{};
        for (int row = 0; row < 4; ++row) {
            for (int x = 0; x < 8; ++x) {
                uint8_t *pixel = &source[row*stride+x*4];
                pixel[0] = static_cast<uint8_t>(x*30);
                pixel[1] = static_cast<uint8_t>(row*50);
                pixel[2] = 170;
            }
        }
        output.fill(99);
        evs_timing timing{};
        const double identity[] = {1,0,0, 0,1,0, 0,0,1};
        const double zero[9]{};
        const double rounds_singular[] = {1,1,0, 1,1+1e-9,0, 0,0,1};
        const double nonfinite[] = {1,0,0, 0,std::numeric_limits<double>::quiet_NaN(),0, 0,0,1};
        const auto process = [&](int format, size_t size, const double *matrix) {
            return evs_process(ctx, 42, format, source.data(), size, stride, EVS_BGRA8888,
                               output.data(), output.size(), stride, matrix, &timing, error, sizeof(error));
        };
        require(process(999, source.size(), identity) == EVS_INVALID, "Unsupported format accepted");
        require(process(EVS_BGRX8888, 40, identity) == EVS_INVALID, "Short plane accepted");
        require(process(EVS_BGRX8888, source.size(), zero) == EVS_INVALID, "Singular homography accepted");
        require(process(EVS_BGRX8888, source.size(), rounds_singular) == EVS_INVALID,
                "Singular float32 homography accepted");
        require(process(EVS_BGRX8888, source.size(), nonfinite) == EVS_INVALID, "Nonfinite homography accepted");
        require(process(EVS_BGRX8888, source.size(), nullptr) == EVS_INVALID, "Null homography accepted");
        require(evs_process(ctx, 42, EVS_BGRX8888, source.data(), source.size(), stride+1,
                            EVS_BGRA8888, output.data(), output.size(), stride, identity, &timing, error,
                            sizeof(error)) == EVS_INVALID, "Misaligned row stride accepted");
        require(process(EVS_BGRX8888, source.size(), identity) == EVS_OK, error);
        require(timing.frame_id == 42, "Frame ID not preserved");
        for (int row = 0; row < 4; ++row) {
            for (int x = 0; x < 8; ++x) {
                const int offset = row*stride+x*4;
                require(std::memcmp(&output[offset], &source[offset], 3) == 0
                        && output[offset+3] == 255, "Identity or channel order wrong");
            }
            require(output[row*stride+32] == 99, "Output padding was overwritten");
        }
        require(evs_destroy(ctx) == EVS_OK, "Cleanup failed");
    }

    // A realistic, non-power-of-two texture exercises driver sampler precision.
    constexpr int width = 640, height = 360, stride = width*4;
    const int status = evs_create(width, height, 0, &ctx, error, sizeof(error));
    require(status == EVS_OK, error);
    std::vector<uint8_t> input(stride*height), output(input.size());
    for (size_t i = 0; i < input.size(); i += 4) {
        input[i] = static_cast<uint8_t>(i % 251);
        input[i+1] = static_cast<uint8_t>((i/29) % 256);
        input[i+2] = static_cast<uint8_t>((i/41) % 256);
        input[i+3] = 255;
    }
    const double identity[] = {1,0,0, 0,1,0, 0,0,1};
    evs_timing timing{};
    require(evs_process(ctx, 1, EVS_BGRX8888, input.data(), input.size(), stride, EVS_BGRA8888,
                        output.data(), output.size(), stride, identity, &timing, error, sizeof(error))
            == EVS_OK, error);
    require(input == output, "Non-power-of-two identity must preserve the complete frame");
    require(evs_destroy(ctx) == EVS_OK, "Cleanup failed");
}
