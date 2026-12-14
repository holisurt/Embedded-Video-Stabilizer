# D2-NATIVE-001 — C++17 EGL/GLES frame backend

**PASS.** `native/` owns the EGL context, GLSL program, textures and framebuffer. `gpu.NativeWarp` borrows explicit strided BGRX and BGRA planes with reusable storage and shares the Day 1 request's inverse. A single synchronous ctypes invocation carries frame ID, homography, stride and timing. GPU completion is synchronous at readback; upload/draw values are CPU submission times.

Host and ARM64 CMake/CTest exited 0. The native test validates dimensions, formats, invalid transforms, row padding, resource reuse, exact identity and cleanup, including a 640×360 identity regression. The host UBSan/ASan test also passed with leak checking disabled because sandbox ptrace prevented LeakSanitizer from running. On Pi, the Python integration passed against V3D 4.2.14.0 and preserved 30/30 frames including the 15-frame drain. Deployment evidence is in [D2-ENV-001](D2-ENV-001.md).
