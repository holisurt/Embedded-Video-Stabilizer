#pragma once
#include <stdint.h>
#include <stddef.h>
struct evs_warp;
struct exp_b2b_stats {
    uint64_t input_upload_ns, mask_upload_ns, draw_ns, gpu_finish_ns;
    uint64_t count_ns, valid_pixels;
};
extern "C" int exp_b2b_init(evs_warp*, unsigned, const int*, int, bool, char*, size_t);
extern "C" int exp_b2b_render(evs_warp*, unsigned, const uint8_t*, int,
    const double*, const uint8_t*, int, const uint8_t*, int, exp_b2b_stats*, char*, size_t);
