#include "raw_crop.hpp"

#include <opencv2/imgproc.hpp>

#if defined(__aarch64__) && !defined(__AARCH64EB__)
#include <arm_neon.h>
#endif

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace xyz {
namespace {

constexpr int scale = cv::INTER_TAB_SIZE;
constexpr int channels = 4;

#if defined(__aarch64__) && !defined(__AARCH64EB__)
// Fetch the left and right BGRA texels of two output pixels from a source row.
uint16x8_t horizontal(const std::uint8_t *line, int first, int second,
                     uint8x8_t right_weight) {
    const auto a = vreinterpret_u32_u8(vld1_u8(line + channels*first));
    const auto b = vreinterpret_u32_u8(vld1_u8(line + channels*second));
    const auto taps = vtrn_u32(a, b);
    const auto left = vreinterpret_u8_u32(taps.val[0]);
    const auto right = vreinterpret_u8_u32(taps.val[1]);
    return vmlal_u8(vmull_u8(left, vsub_u8(vdup_n_u8(scale), right_weight)), right, right_weight);
}
#endif

}  // namespace

RawCrop::RawCrop(double zoom) {
    if (!std::isfinite(zoom) || zoom < 1)
        throw std::invalid_argument("RAW crop requires finite zoom of at least one");
    const Mat3 inverse = center_zoom(zoom).inv();
    const auto sample = [](double coordinate, int length) -> Sample {
        // Match warpPerspective's 1/32-pixel bins. At the last texel,
        // use the preceding pair with all weight on its second texel.
        const int fixed = cvRound(coordinate*scale);
        const int left = std::min(fixed/scale, length-2);
        return {left, fixed - left*scale};
    };
    for (int x = 0; x < width; ++x)
        columns_[x] = sample(inverse(0,0)*x + inverse(0,2), width);
    for (int y = 0; y < height; ++y)
        rows_[y] = sample(inverse(1,1)*y + inverse(1,2), height);
}

void RawCrop::apply(const cv::Mat &source, cv::Mat &panel) const {
    for (int y = 0; y < height; ++y) {
        const auto row = rows_[y];
        const auto *top = source.ptr<std::uint8_t>(row.pixel);
        const auto *bottom = source.ptr<std::uint8_t>(row.pixel+1);
        auto *dest = panel.ptr<std::uint8_t>(y);
#if defined(__aarch64__) && !defined(__AARCH64EB__)
        // Keep the exact, unrounded horizontal result in 16 bits. Round
        // only after the vertical blend so both paths use the same weights.
        const auto top_weight = vdup_n_u16(scale - row.fraction);
        const auto bottom_weight = vdup_n_u16(row.fraction);
        for (int x = 0; x < width; x += 2) {
            const auto first = columns_[x];
            const auto second = columns_[x+1];
            constexpr std::uint64_t repeat = 0x01010101;
            const auto right_weight = vcreate_u8(repeat*first.fraction | (repeat*second.fraction << 32));
            const auto upper = horizontal(top, first.pixel, second.pixel, right_weight);
            const auto lower = horizontal(bottom, first.pixel, second.pixel, right_weight);
            const auto lo = vmlal_u16(vmull_u16(vget_low_u16(upper), top_weight),
                                       vget_low_u16(lower), bottom_weight);
            const auto hi = vmlal_u16(vmull_u16(vget_high_u16(upper), top_weight),
                                       vget_high_u16(lower), bottom_weight);
            const auto blended = vcombine_u16(vrshrn_n_u32(lo, 2*cv::INTER_BITS),
                                              vrshrn_n_u32(hi, 2*cv::INTER_BITS));
            vst1_u8(dest + channels*x, vmovn_u16(blended));
        }
#else
        for (const auto column : columns_) {
            const auto *upper = top + channels*column.pixel;
            const auto *lower = bottom + channels*column.pixel;
            const int right = column.fraction, left = scale - right;
            for (int channel = 0; channel < channels; ++channel) {
                const int a = upper[channel]*left + upper[channel+channels]*right;
                const int b = lower[channel]*left + lower[channel+channels]*right;
                const int sum = a*(scale-row.fraction) + b*row.fraction;
                *dest++ = (sum + scale*scale/2) / (scale*scale);
            }
        }
#endif
    }
}

}  // namespace xyz
