#!/usr/bin/env python3
from pathlib import Path
import sys
root=Path(sys.argv[1]); w=root/'warp.cpp'; r=root/'xyz/render.cpp'
def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'Expected one anchor, got {s.count(a)}: {a[:150]!r}')
    return s.replace(a,b,1)
s=w.read_text()
s=once(s,'#include <thread>','#include <thread>\n#include <vector>')
s=once(s,'    bool current = false;','''    bool current = false;
    struct DirectTarget { EGLImageKHR image=EGL_NO_IMAGE_KHR; GLuint texture=0, fbo=0; };
    std::vector<DirectTarget> direct_targets;
    PFNEGLDESTROYIMAGEKHRPROC direct_destroy=nullptr;
    GLuint direct_mask=0, direct_program=0, count_program=0, count_texture=0, count_fbo=0;
    GLint direct_transform=-1;
    int count_w=0,count_h=0;
    std::vector<uint8_t> count_bytes;''')
s=once(s,'        if (current) {','''        if (current) {
            glDeleteProgram(direct_program);
            glDeleteProgram(count_program);
            glDeleteFramebuffers(1,&count_fbo);
            glDeleteTextures(1,&count_texture);
            glDeleteTextures(1,&direct_mask);
            for (auto &t : direct_targets) {
                glDeleteFramebuffers(1,&t.fbo);
                glDeleteTextures(1,&t.texture);
                if (t.image != EGL_NO_IMAGE_KHR && direct_destroy) direct_destroy(display,t.image);
            }''')
s+='\n#include "direct_impl.hpp"\n'
t=r.read_text()
if 'EVS_EXP05C1B1' not in t or 'EVS_EXP05C1B2A' in t:raise ValueError('Expected passed B1 source, not B2A audit source')
t=once(t,'#include "render.hpp"','#include "render.hpp"\n#include "direct_api.h"')
t=once(t,'private:\n    const Rectifier &rectifier_;','''    void init_direct(const std::vector<int> &fds, int stride) {
        char error[1024]{};
        if (!gpu_ || exp_b2b_init(gpu_.get(), static_cast<unsigned>(fds.size()), fds.data(), stride, error, sizeof(error)) != EVS_OK)
            throw std::runtime_error(std::string("GPU direct init: ")+error);
    }
    exp_b2b_stats direct(const cv::Mat &input, const Mat3 &inverse, unsigned slot) {
        const auto support = rectifier_.mask(inverse);
        exp_b2b_stats s{};
        char error[1024]{};
        if (exp_b2b_render(gpu_.get(), slot, input.data, static_cast<int>(input.step), inverse.val,
                           support.data, static_cast<int>(support.step), &s, error, sizeof(error)) != EVS_OK)
            throw std::runtime_error(std::string("GPU direct render: ")+error);
        return s;
    }
private:
    const Rectifier &rectifier_;''')
t=once(t,'    const bool exp_direct = exp_env && std::string(exp_env) == "1";','''    const bool exp_direct = exp_env && std::string(exp_env) == "1";
    const char *b2b_env = std::getenv("EVS_EXP05C1B2B");
    const bool b2b = b2b_env && std::string(b2b_env) == "1";
    if (b2b && (!exp_direct || config_.backend != "v3d" || config_.paired || config_.stamp || !config_.udp.empty()))
        throw std::runtime_error("B2B requires direct encoder, V3D, unstamped stabilized replay");
    std::ofstream direct_csv;''')
t=once(t,'                                                           [] { return now_ns(); });','''                                                           [] { return now_ns(); }, !b2b || config_.dump);
        if (b2b) {
            if (direct_encoder->raw_pitch() != width*4 || direct_encoder->raw_size() != width*height*4)
                throw std::runtime_error("B2B requires exact validated stride and sizeimage");
            warper.init_direct(direct_encoder->raw_fds(), static_cast<int>(direct_encoder->raw_pitch()));
            direct_csv = output_file(config_.output/"gpu_direct.csv");
            direct_csv << "output_index,frame_id,slot,input_upload_ns,mask_upload_ns,draw_ns,gpu_finish_ns,count_ns,audit_read_ns,valid_pixels,ready_ns\\n";
        }''')
t=once(t,'            warper.apply(frame.rectified, inverse, frame.id, output, mask, timing);','''            if (b2b) {
                exp_b2b_stats s{};
                unsigned slot = 0;
                Ns ready = 0, audit_ns = 0;
                submitted = direct_encoder->write_gpu(stats_.submitted, [&](unsigned i,int fd,const void* mapped,unsigned stride) {
                    slot = i;
                    s = warper.direct(frame.rectified, inverse, i);
                    valid_pixels = static_cast<int>(s.valid_pixels);
                    timing.upload_submit_ns = s.input_upload_ns;
                    timing.draw_submit_ns = s.draw_ns;
                    // readback_ns refers to full image readback. Compact count is logged separately.
                    timing.readback_ns = 0;
                    if (config_.dump) {
                        const Ns start_audit = now_ns();
                        if (!mapped) throw std::runtime_error("B2B audit mapping absent");
                        output.create(size,CV_8UC4); mask.create(size,CV_8UC1);
                        exp05c1b1::syncbuf(fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);
                        for (int y=0;y<height;++y) {
                            const auto* src=static_cast<const uint8_t*>(mapped)+static_cast<size_t>(y)*stride;
                            auto* dst=output.ptr<uint8_t>(y); auto* mk=mask.ptr<uint8_t>(y);
                            for (int x=0;x<width;++x) {
                                dst[4*x]=src[4*x+2]; dst[4*x+1]=src[4*x+1]; dst[4*x+2]=src[4*x]; dst[4*x+3]=src[4*x+3];
                                mk[x]=src[4*x+3];
                            }
                        }
                        exp05c1b1::syncbuf(fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);
                        if (cv::countNonZero(mask)!=valid_pixels) throw std::runtime_error("GPU compact count disagrees with actual mapped encoder alpha");
                        write_pixels(pixels, output); write_pixels(valid, mask);
                        if (!pixels || !valid) throw std::runtime_error("B2B audit dump write failed");
                        audit_ns = now_ns()-start_audit;
                    } else if (mapped) throw std::runtime_error("Unexpected CPU mapping in B2B measured path");
                    ready = now_ns();
                });
                warp_ns = ready-render_start; // includes slot acquisition, CPU support mask, GPU and compact count (audit if enabled)
                pipe_ns = submitted-ready; // actual QBUF and lock wait; not a raw pipe
                direct_csv << stats_.submitted << ',' << frame.id << ',' << slot << ',' << s.input_upload_ns << ','
                    << s.mask_upload_ns << ',' << s.draw_ns << ',' << s.gpu_finish_ns << ',' << s.count_ns << ','
                    << audit_ns << ',' << valid_pixels << ',' << ready << '\\n';
                if (!direct_csv) throw std::runtime_error("B2B GPU CSV write failed");
            } else {
            warper.apply(frame.rectified, inverse, frame.id, output, mask, timing);''')
t=once(t,'''        } else if (decision.status == "invalid") {''','''            } // original CPU readback / copy branch
        } else if (decision.status == "invalid") {''')
# Ensure all GPU audit data flushed before success.
t=once(t,'    ledger.close();','''    if (b2b) { direct_csv.close(); if (!direct_csv) throw std::runtime_error("B2B GPU CSV flush failed"); }
    ledger.close();''')
w.write_text(s);r.write_text(t)
print('Patch PASS: direct branch only; original shader, pose, CPU rectification and B1 copy path retained')
