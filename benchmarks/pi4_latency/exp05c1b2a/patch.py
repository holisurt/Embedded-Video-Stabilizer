#!/usr/bin/env python3
"""Add a side-by-side GPU audit to a copy of the passed C1B1 source. Fail on unexpected anchors."""
from pathlib import Path
import sys
root=Path(sys.argv[1]); w=root/'warp.cpp'; r=root/'xyz/render.cpp'
def once(s,a,b):
    if s.count(a)!=1:raise ValueError(f'Expected exactly one anchor, found {s.count(a)}: {a!r}')
    return s.replace(a,b,1)
s=w.read_text()
s=once(s,'#include <GLES3/gl3.h>','#include <GLES3/gl3.h>\n#include <sys/mman.h>\n#include <unistd.h>')
s=once(s,'    bool current = false;','''    bool current = false;
    // EXP05C1B2A scratch resources, owned by the existing render thread.
    int audit_fd = -1;
    size_t audit_bytes = 0;
    void *audit_map = MAP_FAILED;
    EGLImageKHR audit_image = EGL_NO_IMAGE_KHR;
    PFNEGLDESTROYIMAGEKHRPROC audit_destroy = nullptr;
    GLuint audit_target = 0, audit_fbo = 0, audit_mask = 0, audit_program = 0;
    GLint audit_transform = -1;''')
s=once(s,'        if (current) {','''        if (current) {
            glDeleteProgram(audit_program);
            glDeleteFramebuffers(1, &audit_fbo);
            glDeleteTextures(1, &audit_target);
            glDeleteTextures(1, &audit_mask);
            if (audit_image != EGL_NO_IMAGE_KHR && audit_destroy)
                audit_destroy(display, audit_image);''')
s=once(s,'        eglReleaseThread();','''        eglReleaseThread();
        if (audit_map != MAP_FAILED) munmap(audit_map, audit_bytes);
        if (audit_fd >= 0) close(audit_fd);''')
s+='\n#include "audit_impl.hpp"\n'
t=r.read_text()
if 'EVS_EXP05C1B1' not in t:raise ValueError('Expected C1B1 patched render.cpp')
t=once(t,'#include "render.hpp"','#include "render.hpp"\n#include "audit_api.h"')
t=once(t,'private:\n    const Rectifier &rectifier_;','''    void audit(const cv::Mat &input, const Mat3 &inverse, std::int64_t id,
               const cv::Mat &expected, const cv::Mat &expected_mask, std::ostream &csv) {
        if (!gpu_) throw std::runtime_error("Audit requires GPU backend");
        // Recompute original rectification support BEFORE intersection with shader alpha.
        // This is audit-only; the existing Warper::apply and original outputs remain intact.
        const auto support = rectifier_.mask(inverse);
        exp_b2a_stats a{};
        char error[1024]{};
        if (exp_b2a_audit(gpu_.get(), input.data, static_cast<int>(input.step), inverse.val,
                         support.data, static_cast<int>(support.step), expected.data,
                         static_cast<int>(expected.step), expected_mask.data,
                         static_cast<int>(expected_mask.step), &a, error, sizeof(error)) != EVS_OK)
            throw std::runtime_error(std::string("GPU DMA-BUF audit: ")+error);
        csv << id << ',' << a.pixels << ',' << a.different_pixels << ',' << a.different_bytes
            << ',' << a.abs_sum << ',' << a.max_error << ',' << a.mask_mismatch
            << ',' << a.invalid_nonzero << ',' << a.valid_pixels << ',' << a.input_upload_ns
            << ',' << a.mask_upload_ns << ',' << a.draw_ns << ',' << a.finish_ns << ',' << a.check_ns << '\\n';
        if (!csv) throw std::runtime_error("Audit CSV write failed");
    }
private:
    const Rectifier &rectifier_;''')
t=once(t,'    Warper warper(config_.backend, rectifier_);','''    Warper warper(config_.backend, rectifier_);
    const char *b2a_env = std::getenv("EVS_EXP05C1B2A");
    const bool b2a = b2a_env && std::string(b2a_env) == "1";
    std::ofstream audit_csv;
    if (b2a) {
        if (config_.backend != "v3d" || !config_.udp.empty() || config_.paired || config_.stamp)
            throw std::runtime_error("B2A audit requires unstamped stabilized V3D replay");
        audit_csv = output_file(config_.output/"gpu_direct_audit.csv");
        audit_csv << "frame_id,pixels,different_pixels,different_bytes,abs_sum,max_error,mask_mismatch,invalid_nonzero,valid_pixels,input_upload_ns,mask_upload_ns,draw_ns,finish_ns,check_ns\\n";
    }''')
t=once(t,'            warper.apply(frame.rectified, inverse, frame.id, output, mask, timing);','''            warper.apply(frame.rectified, inverse, frame.id, output, mask, timing);
            if (b2a) warper.audit(frame.rectified, inverse, frame.id, output, mask, audit_csv);''')
w.write_text(s);r.write_text(t)
print('Patch PASS: original warp shader and Warper::apply untouched; new audit branch only')
