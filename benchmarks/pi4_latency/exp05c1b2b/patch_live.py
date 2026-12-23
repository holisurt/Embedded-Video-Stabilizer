#!/usr/bin/env python3
"""Apply the DEMO04 experiment only to a fresh copy of the verified B2B native tree."""
from pathlib import Path
import sys
root=Path(sys.argv[1]).resolve(); here=Path(__file__).resolve().parent
for rel in ("warp.cpp","direct_api.h","direct_impl.hpp","xyz/render.cpp","xyz/dmabuf_encoder.hpp"):
    f=root/rel
    if f.is_symlink() or not f.is_file() or root not in f.resolve().parents:
        raise SystemExit("Unsafe/missing patch target: "+str(f))
for rel,name in [('xyz/dmabuf_encoder.hpp','dmabuf_encoder.hpp'),('direct_api.h','direct_api.h'),('direct_impl.hpp','direct_impl.hpp')]:
    if (root/rel).read_bytes()!=(here/name).read_bytes():
        raise SystemExit('B2B source mismatch: '+rel+'; no deployment modified')
def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'Expected one anchor, got {s.count(a)}: {a[:160]!r}')
    return s.replace(a,b,1)
# Add paired resources to the existing GL context (single-panel path unchanged).
w=root/'warp.cpp';s=w.read_text()
s=once(s,'    GLint direct_transform=-1;', '''    GLint direct_transform=-1, panel_x=-1;
    bool direct_paired=false;
    GLuint raw_panel_texture=0, raw_panel_program=0;''')
s=once(s,'            glDeleteProgram(direct_program);','''            glDeleteProgram(raw_panel_program);
            glDeleteTextures(1,&raw_panel_texture);
            glDeleteProgram(direct_program);''')
# Extend existing API, pass CPU RawCrop pixels into a second texture. No full GPU image readback.
h=root/'direct_api.h';a=h.read_text()
a=once(a,'const int*, int, char*, size_t);','const int*, int, bool, char*, size_t);')
a=once(a,'const double*, const uint8_t*, int, exp_b2b_stats*, char*, size_t);','const double*, const uint8_t*, int, const uint8_t*, int, exp_b2b_stats*, char*, size_t);')
p=root/'direct_impl.hpp';g=p.read_text()
g=once(g,'const int* fds,int pitch,char* error','const int* fds,int pitch,bool paired,char* error')
g=once(g,'pitch==c->width*4&&n==4','pitch==c->width*4*(paired?2:1)&&n==4')
g=once(g,'        auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>', '        c->direct_paired=paired;\n        auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>')
g=once(g,'EGL_WIDTH,c->width,EGL_HEIGHT,c->height','EGL_WIDTH,c->width*(paired?2:1),EGL_HEIGHT,c->height')
g=once(g,'        c->direct_program=b2b_program(frag.c_str());glUseProgram(c->direct_program);', '''        // For paired output, the right panel's coordinates are still 0..959 locally.
        if(paired){
            b2b_replace(frag,"uniform highp sampler2D support_mask;","uniform highp sampler2D support_mask;\\nuniform highp float panel_x;");
            b2b_replace(frag,"ivec2(gl_FragCoord.xy)","ivec2(gl_FragCoord.xy-vec2(panel_x,0.0))");
            b2b_replace(frag,"gl_FragCoord.xy - vec2(0.5)","gl_FragCoord.xy - vec2(panel_x,0.0) - vec2(0.5)");
        }
        c->direct_program=b2b_program(frag.c_str());glUseProgram(c->direct_program);''')
g=once(g,'        // One compact RGBA8 pixel per 8x8 tile.', '''        if(paired){
            c->panel_x=glGetUniformLocation(c->direct_program,"panel_x");
            b2b_require(c->panel_x>=0,"Paired panel offset missing");
            glUniform1f(c->panel_x,float(c->width));
            // Exact CPU RawCrop output: copy texels, swizzle BGRA to encoder RGBA.
            const char* raw_frag=R"GLSL(#version 300 es
precision highp float;
uniform highp sampler2D raw_panel;
out vec4 pixel;
void main(){pixel=texelFetch(raw_panel,ivec2(gl_FragCoord.xy),0).bgra;}
)GLSL";
            c->raw_panel_program=b2b_program(raw_frag);glUseProgram(c->raw_panel_program);
            glUniform1i(glGetUniformLocation(c->raw_panel_program,"raw_panel"),0);
            glActiveTexture(GL_TEXTURE0);glGenTextures(1,&c->raw_panel_texture);glBindTexture(GL_TEXTURE_2D,c->raw_panel_texture);
            glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,c->width,c->height);
            glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
        }
        // One compact RGBA8 pixel per 8x8 tile.''')
g=once(g,'uniform highp ivec2 dimensions;','uniform highp ivec2 dimensions;\nuniform highp int count_offset;')
g=once(g,'texelFetch(rendered,p,0).a','texelFetch(rendered,p+ivec2(count_offset,0),0).a')
g=once(g,'glUniform2i(glGetUniformLocation(c->count_program,"dimensions"),c->width,c->height);','glUniform2i(glGetUniformLocation(c->count_program,"dimensions"),c->width,c->height);\n        glUniform1i(glGetUniformLocation(c->count_program,"count_offset"),paired?c->width:0);')
g=once(g,'int support_stride,exp_b2b_stats* s','int support_stride,const uint8_t* raw_panel,int raw_stride,exp_b2b_stats* s')
g=once(g,'        GLfloat columns[9]{};', '''        b2b_require(c->direct_paired ? (raw_panel && raw_stride>=c->width*4 && raw_stride%4==0) : !raw_panel,"Paired raw input mismatch");
        GLfloat columns[9]{};''')
g=once(g,'glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);glViewport(0,0,c->width,c->height);','glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);glViewport(c->direct_paired?c->width:0,0,c->width,c->height);')
g=once(g,'glDrawArrays(GL_TRIANGLES,0,3);auto d=Clock::now();glFinish();auto f=Clock::now();','''glDrawArrays(GL_TRIANGLES,0,3);
        if(c->direct_paired){
            glUseProgram(c->raw_panel_program);glViewport(0,0,c->width,c->height);
            glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->raw_panel_texture);
            glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,raw_stride/4);
            glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,raw_panel);
            glDrawArrays(GL_TRIANGLES,0,3);
        }
        auto d=Clock::now();glFinish();auto f=Clock::now();''')
# Existing encoder: add optional encoded packet callback and full encoder-slot SHA256 audit.
e=root/'xyz/dmabuf_encoder.hpp';enc=e.read_text()
enc=once(enc,'#include <cerrno>','#include <cerrno>\n#include <openssl/sha.h>')
enc=once(enc,'    std::ofstream video,submit_log,return_log,capture_log,log;','''    std::ofstream video,submit_log,return_log,capture_log,log,audit_log;
    std::function<void(const uint8_t*,size_t)> packet_sink;
    bool audit=false;
    void hash_slot(const Mem& m,size_t index){
        need(m.ptr!=MAP_FAILED,"Audit requires mapped encoder slot");
        unsigned char digest[SHA256_DIGEST_LENGTH];
        need(SHA256(static_cast<const unsigned char*>(m.ptr),bytes,digest)!=nullptr,"SHA256 failed");
        static constexpr char hex[]="0123456789abcdef";
        audit_log<<index<<',';
        for(auto b:digest) audit_log<<hex[b>>4]<<hex[b&15];
        audit_log<<'\\n';need(bool(audit_log),"Audit hash write failed");
    }''')
enc=once(enc,'video.write(static_cast<char*>(coded[b.index].ptr)+p.data_offset,len);need(bool(video),"H264 write failed");','''video.write(static_cast<char*>(coded[b.index].ptr)+p.data_offset,len);need(bool(video),"H264 write failed");
                if(packet_sink)packet_sink(static_cast<const uint8_t*>(coded[b.index].ptr)+p.data_offset,len);''')
enc=once(enc,'bool map_raw=true):now(std::move(clock)),w(W),h(H){','''bool map_raw=true,
            std::function<void(const uint8_t*,size_t)> sink={},bool hash_audit=false):now(std::move(clock)),w(W),h(H),packet_sink(std::move(sink)),audit(hash_audit){''')
enc=once(enc,'need(w==960&&h==540,"EXP05C1B1 only supports stabilized 960x540 replay");','''need((w==960||w==1920)&&h==540,"DEMO04 requires 960x540 per panel");
        if(audit){need(map_raw,"Audit requires CPU mapping");audit_log.open(dir/"preencode_sha256.csv");need(bool(audit_log),"open audit hash ledger");audit_log<<"output_index,sha256\\n";}''')
enc=once(enc,'control(V4L2_CID_MPEG_VIDEO_BITRATE,2000000,"bitrate");','control(V4L2_CID_MPEG_VIDEO_BITRATE,2000000*(w/960),"bitrate");')
enc=once(enc,'syncbuf(m.handle.fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);','syncbuf(m.handle.fd,DMA_BUF_SYNC_START|(audit?DMA_BUF_SYNC_RW:DMA_BUF_SYNC_WRITE));')
enc=once(enc,'syncbuf(m.handle.fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);const Ns copy_end=now();','if(audit)hash_slot(m,output_index);\n        syncbuf(m.handle.fd,DMA_BUF_SYNC_END|(audit?DMA_BUF_SYNC_RW:DMA_BUF_SYNC_WRITE));const Ns copy_end=now();')
enc=once(enc,'try{render(i,m.handle.fd,m.ptr==MAP_FAILED?nullptr:m.ptr,stride);}catch(...){','''try{render(i,m.handle.fd,m.ptr==MAP_FAILED?nullptr:m.ptr,stride);
            if(audit){syncbuf(m.handle.fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);hash_slot(m,output_index);syncbuf(m.handle.fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);}
        }catch(...){''')
enc=once(enc,'video.close();submit_log.close();return_log.close();capture_log.close();log.close();','if(audit){audit_log.close();need(bool(audit_log),"audit flush failed");}\n        video.close();submit_log.close();return_log.close();capture_log.close();log.close();')
# Patch existing render lane, retain original I420 path when EXP env is off.
r=root/'xyz/render.cpp';t=r.read_text()
t=once(t,'void init_direct(const std::vector<int> &fds, int stride) {','void init_direct(const std::vector<int> &fds, int stride, bool paired) {')
t=once(t,'fds.data(), stride, error, sizeof(error))','fds.data(), stride, paired, error, sizeof(error))')
t=once(t,'exp_b2b_stats direct(const cv::Mat &input, const Mat3 &inverse, unsigned slot) {','exp_b2b_stats direct(const cv::Mat &input, const Mat3 &inverse, unsigned slot, const cv::Mat &raw_panel) {')
t=once(t,'support.data, static_cast<int>(support.step), &s, error, sizeof(error))','support.data, static_cast<int>(support.step), raw_panel.data, raw_panel.empty()?0:static_cast<int>(raw_panel.step), &s, error, sizeof(error))')
t=once(t,'''    if (b2b && (!exp_direct || config_.backend != "v3d" || config_.paired || config_.stamp || !config_.udp.empty()))
        throw std::runtime_error("B2B requires direct encoder, V3D, unstamped stabilized replay");''','''    const char *audit_env=std::getenv("EVS_NICAM_AUDIT");
    const bool audit=audit_env && std::string(audit_env)=="1";
    if (b2b && (!exp_direct || config_.backend != "v3d"))
        throw std::runtime_error("DEMO04 direct requires V3D and V4L2 DMA-BUF encoder");
    if(exp_direct && (config_.stamp || config_.dump))
        throw std::runtime_error("DEMO04 requires --stamp no --dump no; audit uses SHA256, not full dumps");
    if(audit && (!exp_direct || !config_.udp.empty()))
        throw std::runtime_error("DEMO04 hash audit requires offline DMA-BUF path");''')
t=once(t,'    std::unique_ptr<Pipe> encoder;','    std::unique_ptr<Pipe> encoder, mux;')
t=once(t,'''        if (!config_.udp.empty() || config_.paired || config_.stamp || !config_.hardware)
            throw std::runtime_error("EXP05C1B1 requires unstamped stabilized hardware replay");
        direct_encoder = std::make_unique<exp05c1b1::Encoder>(config_.output, output_width, height,
                                                           [] { return now_ns(); }, !b2b || config_.dump);''','''        if (!config_.hardware)
            throw std::runtime_error("DEMO04 requires hardware encoder");
        if(!config_.udp.empty()){
            if(file.string().find_first_of("|[]\\\\'")!=std::string::npos)
                throw std::runtime_error("Invalid tee path");
            const std::string fmt="[f=mpegts:flush_packets=1:max_delay=0:mpegts_flags=+resend_headers]";
            // The hardware encoder already produced H.264; FFmpeg only packetizes it.
            std::vector<std::string> cmd{"ffmpeg","-nostdin","-hide_banner","-loglevel","warning","-n",
                "-fflags","+genpts","-f","h264","-framerate","30","-probesize","32768","-analyzeduration","100000",
                "-i","pipe:0","-map","0:v:0","-an","-c:v","copy",
                "-bsf:v","setts=pts=N:dts=N:duration=1:time_base=1/30","-f","tee",fmt+config_.udp+"|"+fmt+file.string()};
            mux=std::make_unique<Pipe>(cmd,Pipe::Direction::write,config_.output/"mux.log");
        }
        std::function<void(const uint8_t*,size_t)> sink;
        if(mux) sink=[&](const uint8_t* data,size_t n){mux->write(data,n);};
        direct_encoder = std::make_unique<exp05c1b1::Encoder>(config_.output, output_width, height,
                                                           [] { return now_ns(); }, !b2b || audit, sink, audit);''')
t=once(t,'direct_encoder->raw_pitch() != width*4 || direct_encoder->raw_size() != width*height*4','direct_encoder->raw_pitch() != static_cast<unsigned>(output_width*4) || direct_encoder->raw_size() != static_cast<unsigned>(output_width*height*4)')
t=once(t,'warper.init_direct(direct_encoder->raw_fds(), static_cast<int>(direct_encoder->raw_pitch()));','warper.init_direct(direct_encoder->raw_fds(), static_cast<int>(direct_encoder->raw_pitch()), config_.paired);')
t=once(t,'                exp_b2b_stats s{};\n                unsigned slot = 0;','''                cv::Mat raw_panel;
                if(config_.paired){raw_panel=canvas(cv::Rect(0,0,width,height));raw_crop->apply(frame.rectified,raw_panel);}
                exp_b2b_stats s{};
                unsigned slot = 0;''')
t=once(t,'s = warper.direct(frame.rectified, inverse, i);','s = warper.direct(frame.rectified, inverse, i, raw_panel);')
# config_.dump is forbidden in this experiment; remove obsolete full-image mapping branch completely.
start=t.index('                    if (config_.dump) {',t.index('s = warper.direct(frame.rectified, inverse, i, raw_panel);'))
end=t.index('                    ready = now_ns();',start)
t=t[:start]+'''                    if(bool(mapped)!=audit)throw std::runtime_error("Unexpected CPU mapping in direct path");
'''+t[end:]
t=once(t,'                stamp(raw, "RAW / SAME CROP", frame.id);','                if(!exp_direct) stamp(raw, "RAW / SAME CROP", frame.id);')
t=once(t,'            if (config_.stamp || config_.paired)','            if (!exp_direct && (config_.stamp || config_.paired))')
t=once(t,'    if (direct_encoder) direct_encoder->finish();','    if (direct_encoder) {direct_encoder->finish(); if(mux)mux->finish();}')
# Explicit path metadata: legacy metrics boundary differs from QBUF.
t=once(t,'        stats_.renderer = warper.renderer();','''        stats_.renderer = warper.renderer();
        if(exp_direct)stats_.renderer += b2b ? " / DEMO04 GPU-to-DMA-BUF" : " / DEMO04 BGR4 copy";''')
# Write only after all anchors validated.
for path,content in [(w,s),(h,a),(p,g),(e,enc),(r,t)]:path.write_text(content)
print('PATCH PASS: copied B2B runtime; pose/camera/rectification unchanged; paired direct + packet mux + hash audit')
