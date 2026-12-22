#pragma once
#include <stdint.h>
#include <stddef.h>
struct evs_warp;
struct exp_b2a_stats {
    uint64_t mask_upload_ns, input_upload_ns, draw_ns, finish_ns, check_ns;
    uint64_t pixels, different_pixels, different_bytes, abs_sum, max_error;
    uint64_t mask_mismatch, invalid_nonzero, valid_pixels;
};
extern "C" int exp_b2a_audit(evs_warp*, const uint8_t*, int, const double*,
    const uint8_t*, int, const uint8_t*, int, const uint8_t*, int,
    exp_b2a_stats*, char*, size_t);
