---
name: evs-hardware-validation
description: Validate Project 16 Raspberry Pi hardware, device access, camera and IMU acquisition, EGL/GLES, or processed-frame hardware encoding when a hardware task is assigned.
---

# Validate hardware

Use for physical device checks, confirmed SSH access or approved deployment. Use the algorithm skill for offline synthetic checks. Inputs are the approved task, the operator-confirmed device and accessories, and the test IDs in docs/TESTING.md.

1. Confirm board model, OS and architecture with scripts/check_pi.sh. Verify stable 5.1 V / 3 A power and check current and historical throttling before sustained tests.
2. Power down and disconnect power before attaching or removing a camera ribbon or GPIO wiring. Confirm connector orientation, pinout, logic levels and bus against the exact board and breakout with the operator. Leave boot settings untouched without approval.
3. If remote access is needed, get the host and username from the operator, verify the host key, and scope deployment to the project directory. Avoid guessing addresses or probing the network.
4. Confirm camera sensor, modes and timestamps with actual capture metadata. Confirm the IMU bus and device identity, then measure gyro rate, gaps, and timing quality.
5. Record EGL/GLES renderer and warp output. Identify the V4L2 M2M encoder and prove that it receives GPU-processed frames. Verify the resulting stream by decoding it.

Return commands, sanitized outputs and test IDs with PASS, FAIL, SKIPPED, UNVERIFIED or BLOCKED. A disconnected or inaccessible device cannot pass. Done means the requested checks have evidence or a named blocker in docs/HARDWARE.md and the handoff.
