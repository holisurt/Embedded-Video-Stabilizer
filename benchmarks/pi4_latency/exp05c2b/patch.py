#!/usr/bin/env python3
from pathlib import Path
import sys
root=Path(sys.argv[1]); probe=Path(sys.argv[2]).read_text()
def once(s,a,b):
    if s.count(a)!=1: raise ValueError(f'anchor count {s.count(a)}: {a[:150]!r}')
    return s.replace(a,b,1)
def edit(path,fn):
    p=root/path; p.write_text(fn(p.read_text()))
# Reuse the exact validated C2A fragment shader, with integer input and RGBA8 output.
shader=probe.split('static const char* fragment=R"GLSL(',1)[1].split(')GLSL";',1)[0]
assert 'uvec4 result=(sum+uvec4(512u))>>10u;' in shader
helper=r'''
// C2B: initialized once, same context and owner thread as B2B. Maps are sealed C2A outputs.
static GLuint c2b_texture(evs_warp* c, GLuint unit, GLenum internal, GLenum format, GLenum type, const void* data, bool linear=false){
    GLuint tex=0; glActiveTexture(GL_TEXTURE0+unit); glGenTextures(1,&tex); glBindTexture(GL_TEXTURE_2D,tex);
    glTexStorage2D(GL_TEXTURE_2D,1,internal,c->width,c->height);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,linear?GL_LINEAR:GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,linear?GL_LINEAR:GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE); glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
    if(data) glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,format,type,data);
    return tex;
}
static std::vector<uint8_t> c2b_read(const std::string& path,size_t size){
    std::ifstream f(path,std::ios::binary);std::vector<uint8_t> data(size);
    b2b_require(bool(f.read(reinterpret_cast<char*>(data.data()),static_cast<std::streamsize>(size))),"C2B map short/missing");
    char extra; b2b_require(!f.get(extra)&&f.eof(),"C2B map length mismatch");return data;
}
static void c2b_init(evs_warp* c,const char* dir){
    size_t n=size_t(c->width)*c->height;
    auto a=c2b_read(std::string(dir)+"/map1.bin",n*4),b=c2b_read(std::string(dir)+"/map2.bin",n*2),d=c2b_read(std::string(dir)+"/invalid.bin",n);
    glPixelStorei(GL_UNPACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ROW_LENGTH,0);
    c->c2b_raw=c2b_texture(c,0,GL_RGBA8UI,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,nullptr);
    c->c2b_map1=c2b_texture(c,2,GL_RG16I,GL_RG_INTEGER,GL_SHORT,a.data());
    c->c2b_map2=c2b_texture(c,3,GL_R16UI,GL_RED_INTEGER,GL_UNSIGNED_SHORT,b.data());
    c->c2b_invalid=c2b_texture(c,4,GL_R8UI,GL_RED_INTEGER,GL_UNSIGNED_BYTE,d.data());
    // Normalized RGBA8 intermediate; same GL_LINEAR and clamp behavior as original source.
    c->c2b_rect=c2b_texture(c,5,GL_RGBA8,GL_RGBA,GL_UNSIGNED_BYTE,nullptr,true);
    glGenFramebuffers(1,&c->c2b_fbo);glBindFramebuffer(GL_FRAMEBUFFER,c->c2b_fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,c->c2b_rect,0);
    b2b_require(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"C2B rectification FBO incomplete");
    const char* frag=R"GLSL(SHADER)GLSL";
    c->c2b_program=b2b_program(frag);glUseProgram(c->c2b_program);
    const char* names[]={"input_tex","integer_map","fraction_map","invalid_map"};const int units[]={0,2,3,4};
    for(int i=0;i<4;i++){auto loc=glGetUniformLocation(c->c2b_program,names[i]);b2b_require(loc>=0,"C2B missing uniform");glUniform1i(loc,units[i]);}
    b2b_require(glGetError()==GL_NO_ERROR,"C2B init GL error");
}
'''.replace('SHADER',shader)
def warp(s):
    s=once(s,'#include <vector>','#include <vector>\n#include <fstream>\n#include <cstdlib>')
    s=once(s,'    std::vector<uint8_t> count_bytes;', '''    std::vector<uint8_t> count_bytes;
    GLuint c2b_raw=0,c2b_map1=0,c2b_map2=0,c2b_invalid=0,c2b_rect=0,c2b_fbo=0,c2b_program=0;''')
    s=once(s,'            glDeleteProgram(direct_program);','''            glDeleteProgram(c2b_program);
            glDeleteFramebuffers(1,&c2b_fbo);
            GLuint rect_tex[]={c2b_raw,c2b_map1,c2b_map2,c2b_invalid,c2b_rect};
            glDeleteTextures(5,rect_tex);
            glDeleteProgram(direct_program);''')
    return s
edit('warp.cpp',warp)
edit('direct_api.h',lambda s:once(s,'uint64_t count_ns, valid_pixels;','uint64_t count_ns, valid_pixels, rect_draw_ns;'))
def impl(s):
    s=once(s,'struct B2BRestore {',helper+'\nstruct B2BRestore {')
    a='        return EVS_OK;\n    }catch(const std::exception& e){return fail(EVS_GL,error,error_size,e.what());}\n}\nextern "C" int exp_b2b_render'
    s=once(s,a,'''        if(const char* dir=std::getenv("EVS_EXP05C2B_MAPS"); dir && *dir) c2b_init(c,dir);
        return EVS_OK;
    }catch(const std::exception& e){return fail(EVS_GL,error,error_size,e.what());}
}
extern "C" int exp_b2b_render''')
    a='''        glUseProgram(c->direct_program);glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);glViewport(0,0,c->width,c->height);
        glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);
        auto t=Clock::now();glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,input_stride/4);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,input);auto u=Clock::now();'''
    b='''        auto t=Clock::now(),u=t;
        if(c->c2b_program){
            glUseProgram(c->c2b_program);glBindFramebuffer(GL_FRAMEBUFFER,c->c2b_fbo);glViewport(0,0,c->width,c->height);
            glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->c2b_raw);
            glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,input_stride/4);
            glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,input);u=Clock::now();
            glDrawArrays(GL_TRIANGLES,0,3);s->rect_draw_ns=elapsed(u,Clock::now());
            // Same-context command order ensures completed writes before sampling. No intermediate glFinish.
            glUseProgram(c->direct_program);glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);
            glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->c2b_rect);
        }else{
            glUseProgram(c->direct_program);glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);glViewport(0,0,c->width,c->height);
            glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);
            t=Clock::now();glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,input_stride/4);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,input);u=Clock::now();
        }
        auto mask_start=Clock::now();'''
    s=once(s,a,b);s=once(s,'s->mask_upload_ns=elapsed(u,m);','s->mask_upload_ns=elapsed(mask_start,m);');return s
edit('direct_impl.hpp',impl)
def main(s):
    s=once(s,'#include <chrono>','#include <chrono>\n#include <cstdlib>')
    s=once(s,'    const auto paced = choice(args,', '''    const char *rect_maps = std::getenv("EVS_EXP05C2B_MAPS");
    const bool gpu_rect = rect_maps && *rect_maps;
    if (gpu_rect && (config.paired || config.stamp || !config.hardware || config.backend != "v3d" ||
                     !std::getenv("EVS_EXP05C1B1") || std::string(std::getenv("EVS_EXP05C1B1")) != "1" ||
                     !std::getenv("EVS_EXP05C1B2B") || std::string(std::getenv("EVS_EXP05C1B2B")) != "1"))
        throw std::runtime_error("C2B requires B2B V3D unstamped stabilized replay");
    const auto paced = choice(args,''')
    s=once(s,'        frame.rectified = rectifier.apply(pixels);','''        // In C2B this field owns RAW bytes until render time. Clone because decoder reuses pixels.
        frame.rectified = gpu_rect ? pixels.clone() : rectifier.apply(pixels);''')
    s=once(s,'        const auto args = parse(argc, argv, mode);','''        const auto args = parse(argc, argv, mode);
        const char* rect_maps = std::getenv("EVS_EXP05C2B_MAPS");
        if (rect_maps && *rect_maps && mode != "replay") throw std::runtime_error("C2B replay only");''')
    return s
edit('xyz/main.cpp',main)
edit('xyz/render.cpp',lambda s:once(once(s,'audit_read_ns,valid_pixels,ready_ns\\n','audit_read_ns,valid_pixels,ready_ns,rect_draw_ns\\n'),"<< audit_ns << ',' << valid_pixels << ',' << ready << '\\n';","<< audit_ns << ',' << valid_pixels << ',' << ready << ',' << s.rect_draw_ns << '\\n';"))
print('Patch PASS: exact C2A shader, RAW clone before lookahead, two GPU passes after lookahead; original B2B path preserved')
