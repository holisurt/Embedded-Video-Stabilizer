#ifndef EVS_WARP_H
#define EVS_WARP_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct evs_warp evs_warp;

enum evs_status { EVS_OK, EVS_INVALID, EVS_EGL, EVS_GL, EVS_RENDERER };
enum evs_format { EVS_BGRX8888 = 1, EVS_BGRA8888 = 2 };

typedef struct {
    uint64_t frame_id;
    uint64_t upload_submit_ns;
    uint64_t draw_submit_ns;
    uint64_t readback_ns;
} evs_timing;

/* One context per process. Call all functions on its creating thread. */
int evs_create(int width, int height, int require_v3d, evs_warp **out, char *error, size_t error_size);
const char *evs_renderer(const evs_warp *ctx);
const char *evs_graphics_info(const evs_warp *ctx);
int evs_destroy(evs_warp *ctx);

/* Strides and lengths are bytes. Row zero is top. Buffers are borrowed through
 * the synchronous call only. Output A=255 for valid pixels, A=0 for invalid.
 * out_to_source is row-major float64 in pixel-center coordinates and already
 * contains inverse crop. Input BGRX padding is ignored. */
int evs_process(evs_warp *ctx, uint64_t frame_id,
                int input_format, const uint8_t *input, size_t input_len, int input_stride,
                int output_format, uint8_t *output, size_t output_len, int output_stride,
                const double out_to_source[9], evs_timing *timing, char *error, size_t error_size);

#ifdef __cplusplus
}
#endif
#endif
