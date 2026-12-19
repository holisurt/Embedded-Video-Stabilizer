#include "pose.hpp"

#include <cmath>
#include <iostream>
#include <stdexcept>
#include <vector>

using namespace xyz;

void expect(bool condition, const char *message) {
    if (!condition)
        throw std::runtime_error(message);
}

int main() {
    try {
        const Quat identity{1, 0, 0, 0};
        for (int k = 0; k < 3; ++k) {
            Vec3 rate{};
            rate[k] = std::acos(-1.0)/2;
            const auto q = integrate(identity, rate, 1.0);
            expect(std::abs(q[0]-std::sqrt(0.5)) < 1e-12 && std::abs(q[k+1]+std::sqrt(0.5)) < 1e-12,
                   "world-to-camera axis sign/order");
        }
        const auto x = integrate(identity, {1, 0, 0}, 0.1);
        const auto xy = integrate(x, {0, 1, 0}, 0.2);
        const auto yx = integrate(integrate(identity, {0, 1, 0}, 0.2), {1, 0, 0}, 0.1);
        expect(xy[3] < 0 && yx[3] > 0, "body increments must left multiply");
        expect(cv::norm(slerp(x, -x, 0.5)-x) < 1e-12, "quaternion hemisphere");

        Profile profile{18'000'000, 1.24, 15, 1, Mat3::eye(), Mat3::eye(), {}};
        std::vector<Decision> result;
        const Vec3 bias{0.01, 0.02, -0.03};
        PoseStream stream(profile, bias, [&](Decision value) { result.push_back(std::move(value)); });
        const auto frame = [&](int id, Ns timestamp) {
            Frame input;
            input.id = id;
            input.sensor_ns = timestamp;
            input.observed_ns = timestamp;
            stream.push_frame(std::move(input));
        };
        frame(0, 17'000'000);
        stream.push_imu({0, 0, 0, bias, true});
        frame(1, 18'000'000);
        expect(result.size() == 1, "first exact IMU pose requires a neighboring observation");
        for (int i = 1; i <= 8; ++i)
            stream.push_imu({i, i*5'000'000LL, 0, bias, true});
        frame(2, 50'500'000);
        frame(3, 63'000'000);
        stream.push_imu({9, 50'000'000, 0, bias, true});
        stream.push_imu({10, 55'000'000, 0, bias, true});
        frame(4, 70'000'000);
        frame(5, 80'000'000);
        stream.finish();
        expect(result.size() == 6, "frame decision accounting");
        expect(result[0].reason == "before_imu_support" && result[3].reason == "imu_discontinuity"
               && result[5].reason == "no_future_imu_support", "gap and support classification");
        for (const int i : {1, 2, 4}) {
            expect(result[i].status == "stabilized" && cv::norm(result[i].measured-identity) < 1e-12,
                   "bias and clipped smoothing");
            expect(cv::norm(result[i].forward-center_zoom(1.24)) < 1e-12, "stationary crop geometry");
        }
        expect(result[1].lookahead_sensor_ns == 50'500'000 && result[4].phase == "tail", "clipped segment and end");
        expect(stream.stats().gaps == 1, "exact 10 ms gap threshold");
        std::cout << "XYZ pose contract passed\n";
    } catch (const std::exception &error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}
