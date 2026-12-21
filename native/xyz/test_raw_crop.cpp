#include "raw_crop.hpp"

#include <opencv2/imgproc.hpp>

#include <iostream>
#include <stdexcept>

namespace {

void test_paired_framing() {
    using namespace xyz;
    const auto extra = center_zoom(paired_crop_zoom);
    const auto inverse = extra.inv();
    const auto expect = [&](const Vec3 &output, const Vec3 &framed) {
        if (cv::norm(inverse * output - framed) > 1e-10)
            throw std::runtime_error("Paired crop changed the retained rectangle or its center");
    };
    expect({-0.5, -0.5, 1}, {63.5, 35.5, 1});
    expect({959.5, 539.5, 1}, {895.5, 503.5, 1});
    expect({479.5, 269.5, 1}, {479.5, 269.5, 1});

    // Synthetic coordinate ramps make both axes sensitive to a framing shift.
    cv::Mat source(size, CV_8UC4);
    for (int y = 0; y < height; ++y)
        for (int x = 0; x < width; ++x)
            source.at<cv::Vec4b>(y,x) = {static_cast<std::uint8_t>(x/4),
                                        static_cast<std::uint8_t>(y/3), 40, 255};
    constexpr double zoom = 1.24;
    const auto base = center_zoom(zoom);
    cv::Mat framed, two_pass, stabilized, raw(size, CV_8UC4);
    cv::warpPerspective(source, framed, base, size, cv::INTER_LINEAR);
    cv::resize(framed(cv::Rect(64, 36, 832, 468)), two_pass, size, 0, 0, cv::INTER_LINEAR);
    cv::warpPerspective(source, stabilized, (extra * base).inv(), size,
                        cv::INTER_LINEAR | cv::WARP_INVERSE_MAP);
    RawCrop(paired_crop_zoom * zoom).apply(source, raw);
    if (cv::norm(raw, stabilized, cv::NORM_INF) != 0)
        throw std::runtime_error("Paired RAW and identity stabilization use different geometry");
    if (cv::norm(raw, two_pass, cv::NORM_INF) > 1)
        throw std::runtime_error("Fused crop differs from the two-pass coordinate ramp");
}

}  // namespace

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
        test_paired_framing();
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
