#pragma once

#include "pose.hpp"

#include <array>

namespace xyz {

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
