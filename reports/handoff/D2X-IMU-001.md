# D2X-IMU-001 — Stationarity and timing repeatability

**PASS.** The operator confirmed the independent MPU6050 was stationary. At the preserved Day 2 Pi revision, ten independent normal startup/bias runs passed with the original stationarity gate, followed by one 600-second IMU-only run. The acquisition driver and bias estimator were kept unchanged.

| Measurement | Result |
| --- | --- |
| Ten accepted windows, bias peak-to-peak by axis | 0.001998, 0.000490, 0.000497 rad/s |
| 600 s active interval | 119966 observations, 199.9425 Hz |
| Interval std / P95 / max | 0.638 / 6.235 / 6.991 ms |
| Nonmonotonic / >10 ms / ID discontinuities | 0 / 0 / 0 |
| Burst-read P95 | 3.586 ms |
| Mean gyro rate | −0.048082, +0.055407, −0.014905 rad/s |
| First-to-last minute mean change | −0.000092, +0.000157, +0.000067 rad/s |
| Device sensor temperature register range | 27.63–28.24 °C |

Temperature uses signed TEMP_OUT / 340 + 36.53 and reflects the sensor's die estimate. [MPU-6050 Register Map, §4.18](https://invensense.tdk.com/wp-content/uploads/2015/02/MPU-6000-Register-Map.pdf#page=30)

The original failed window's final 200 logged IDs and the recorded retry's matching 200 IDs had per-axis gyro standard deviations of (0.020866, 0.034643, 0.019290) versus (0.000972, 0.000766, 0.000676) rad/s. Their effective rates were 200.165 Hz and 199.815 Hz, read P95 was about 1.608 ms in both, and maximum intervals were 5.179 ms and 5.154 ms. No ID or timing discontinuity coincided with the rejection. The failing values show an elevated, heavy-tailed transient above the 0.015 rad/s gate. There is no independent observation identifying mechanical movement, vibration or an electrical transient. The warm-up and thresholds were preserved. Smoothing or clipping outliers could make an unverified interval appear stationary.

Raw CSV and report files are in `outputs/day2x/imu/` and the original retry in `outputs/day2x/original-pi/outputs/imu540-retest/`. `outputs/day2x/imu/analysis.json` includes the ten individual bias windows and per-minute means. Compare these IMU-only results against the live workload report in D2X-STRESS-001. Poll timestamps are host data-ready observations. The tests do not determine physical sensor sample time or motion-based sensor alignment.
