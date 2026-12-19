#include "raw_crop.hpp"

#include <opencv2/imgproc.hpp>

#include <iostream>
#include <stdexcept>

int main() {
    using namespace xyz;
    cv::RNG random(19);  // Synthetic BGRA fixture exercises all interpolation weights.
    cv::Mat source(size, CV_8UC4);
    cv::Mat canvas(height, width*2, CV_8UC4);
    const cv::Scalar right_marker(20, 35, 210, 255);
    canvas.setTo(right_marker);
    auto raw = canvas(cv::Rect(0, 0, width, height));
    const auto right = canvas(cv::Rect(width, 0, width, height));
    try {
        for (const double zoom : {1.0, 1.12, 1.24, 1.73}) {
            RawCrop crop(zoom);
            for (int frame = 0; frame < 3; ++frame) {
                random.fill(source, cv::RNG::UNIFORM, 0, 256);
                cv::Mat reference;
                cv::warpPerspective(source, reference, center_zoom(zoom).inv(), size,
                                    cv::INTER_LINEAR | cv::WARP_INVERSE_MAP);
                crop.apply(source, raw);
                if (cv::norm(raw, reference, cv::NORM_INF) != 0)
                    throw std::runtime_error("RAW panel differs from the original fixed-crop warp");
                if (cv::norm(right, cv::Mat(size, CV_8UC4, right_marker), cv::NORM_INF) != 0)
                    throw std::runtime_error("RAW crop overwrote the adjacent panel");
            }
        }
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
