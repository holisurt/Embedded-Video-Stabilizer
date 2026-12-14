# D2X-NATIVE-001 — C ABI, subprocess and ownership robustness

**PASS** for the native and runtime contract tests. Supported paths now verify the space required by each stride and reject a singular post-conversion float32 homography. Python checks backing extent for views, keeps ordinary padded valid input, and allocates output only after EGL accepts the context. The ordinary RGBA/BGR byte order, positive strides, native resource ownership and exact integer texels are preserved.

Focused tests exercise nulls, oversized initialization, malformed homography, nonfinite coefficients, wrong format, short plane, invalid stride, padded readback, reusable buffers and teardown. The isolated malformed-shader build rejects all three repeated initializations and releases the process lease between attempts. An encoder construction fault reaps the real child and closes streams. Injected EAGAIN, broken pipe, zero write, I2C failure and filesystem write setup failure report errors. Repeated or reversed frame IDs/timestamps are rejected before processing. A buffered replay worker stops even if its queue is full.

Host Release CTest passed 2/2 including the malformed shader build. Host ASan/UBSan with LeakSanitizer under the sandbox reproduced an explicit ptrace failure before leak analysis. CTest outside that sandbox passed both native cases with leak detection enabled. This establishes coverage for the exercised calls. Neither a long-lived driver allocation proof nor whole-system leak analysis follows from these short tests.

The audited runtime was built and tested on actual V3D 4.2.14.0. Profiling captures only CPU submission and synchronized readback on the regular path. The PBO development build is a separate explicitly configured variant.
