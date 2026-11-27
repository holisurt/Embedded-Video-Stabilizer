# Raspberry Pi and rig baseline

| Item | Availability and evidence |
| --- | --- |
| Raspberry Pi 4 | Present per operator. Board revision, RAM, OS boot and SSH UNVERIFIED. |
| Camera Module 2 V2.1 and ribbon | Present. Installation, sensor identity, supported modes and capture UNVERIFIED. |
| 64 GB microSD, USB reader, case and heatsink | Present. Card previously held DietPi. Raspberry Pi OS Lite 64-bit imaging initiated per operator. |
| Power supply | Suitable 5.1 V / 3 A supply BLOCKED pending operator confirmation. Previous laptop USB-A power coincided with a red LED going out and green activity continuing to flash. Suspected unstable power. |
| IMU | Purchase and selection PENDING (project status BLOCKED for tests). MPU6050 GY-521 I2C and ICM-42688-P SPI profiles are available. |
| Jumper wires, Ethernet cable, rigid mount, chessboard | Missing or unconfirmed. Mount and chessboard are needed for measured calibration. |
| Ubuntu development laptop | Present. Host smoke tests and integrated AP capabilities verified. |

Power down and remove power before attaching or removing the camera ribbon or GPIO wiring. Confirm the exact breakout, connector orientation, pin assignment, power rails and logic levels with the operator before any wiring. Leave bus number, address, chip select and interrupt unspecified until verified. Check present and historical throttling under a known good supply before load testing. Request approval for boot configuration changes.

Boot from a verified OS image. Obtain the actual hostname, user and IP from the operator or known device UI and verify the SSH host key. Prior scan addresses were the laptop's endpoints and cannot be reused as Pi endpoints. Run `scripts/check_pi.sh` on the Pi for a read-only inventory and interpret the individual outputs. A successful inventory command does not establish camera capture, gyro FIFO timing, GPU warp or encoding.

Record board, OS, Python and tool versions, throttling evidence, sensor modes, actual metadata, actual gyro timing and calibration results as hardware checks are run. Keep sanitized summaries in handoffs and raw private device logs local.
