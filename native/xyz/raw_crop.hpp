#pragma once

#include "pose.hpp"

#include <array>

namespace xyz {

// Additional crop in the already framed, per-panel raster.
inline constexpr int paired_crop_x = 64;
inline constexpr int paired_crop_y = 36;
inline constexpr int paired_crop_width = width - 2*paired_crop_x;
inline constexpr int paired_crop_height = height - 2*paired_crop_y;
static_assert(paired_crop_width*height == paired_crop_height*width);
inline constexpr double paired_crop_zoom = double(width) / paired_crop_width;

// The RAW comparison panel always uses the same rectified center crop.
class RawCrop {
public:
    explicit RawCrop(double zoom);
    void apply(const cv::Mat &source, cv::Mat &panel) const;

private:
    struct Sample {
        int pixel;
        int fraction;
    };
    std::array<Sample, width> columns_;
    std::array<Sample, height> rows_;
};

}  // namespace xyz
