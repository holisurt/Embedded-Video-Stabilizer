// Included in copied warp.cpp. Reuse the original context, input texture and matrix conversion.
#include "direct_api.h"
#include <GLES2/gl2ext.h>

static void b2b_require(bool v,const char* msg){if(!v)throw std::runtime_error(msg);}
static void b2b_replace(std::string& s,const std::string& a,const std::string& b){
    auto p=s.find(a);b2b_require(p!=std::string::npos&&s.find(a,p+a.size())==std::string::npos,"Unexpected original shader");s.replace(p,a.size(),b);
}
static GLuint b2b_program(const char* fragment){
    GLuint v=compile(GL_VERTEX_SHADER,vertex_src), f=0;
    try{f=compile(GL_FRAGMENT_SHADER,fragment);}catch(...){glDeleteShader(v);throw;}
    GLuint p=glCreateProgram();glAttachShader(p,v);glAttachShader(p,f);glLinkProgram(p);glDeleteShader(v);glDeleteShader(f);
    GLint ok=0;glGetProgramiv(p,GL_LINK_STATUS,&ok);if(!ok){char msg[2048]{};glGetProgramInfoLog(p,sizeof(msg),nullptr,msg);glDeleteProgram(p);throw std::runtime_error(msg);}return p;
}
struct B2BRestore {
    evs_warp* c;
    ~B2BRestore(){glUseProgram(c->program);glBindFramebuffer(GL_FRAMEBUFFER,c->framebuffer);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);glViewport(0,0,c->width,c->height);glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,0);glPixelStorei(GL_PACK_ROW_LENGTH,0);glPixelStorei(GL_PACK_ALIGNMENT,4);}
};
extern "C" int exp_b2b_init(evs_warp* c,unsigned n,const int* fds,int pitch,bool paired,char* error,size_t error_size){
    if(!c||!fds||c->owner!=std::this_thread::get_id())return fail(EVS_INVALID,error,error_size,"Bad B2B init arguments");
    B2BRestore restore{c};
    try{
        b2b_require(c->width==960&&c->height==540&&pitch==c->width*4*(paired?2:1)&&n==4&&!c->direct_program,"B2B only supports validated 960x540, four tightly packed slots");
        c->direct_paired=paired;
        auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>(eglGetProcAddress("eglCreateImageKHR"));
        c->direct_destroy=reinterpret_cast<PFNEGLDESTROYIMAGEKHRPROC>(eglGetProcAddress("eglDestroyImageKHR"));
        auto bind=reinterpret_cast<PFNGLEGLIMAGETARGETTEXTURE2DOESPROC>(eglGetProcAddress("glEGLImageTargetTexture2DOES"));
        b2b_require(create&&c->direct_destroy&&bind,"EGL DMA-BUF import functions unavailable");
        c->direct_targets.resize(n);
        constexpr EGLint abgr=EGLint('A'|('B'<<8)|('2'<<16)|('4'<<24));
        for(unsigned i=0;i<n;++i){
            auto& t=c->direct_targets[i];
            EGLint attrs[]={EGL_WIDTH,c->width*(paired?2:1),EGL_HEIGHT,c->height,EGL_LINUX_DRM_FOURCC_EXT,abgr,EGL_DMA_BUF_PLANE0_FD_EXT,fds[i],EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,EGL_DMA_BUF_PLANE0_PITCH_EXT,pitch,EGL_NONE};
            t.image=create(c->display,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,nullptr,attrs);
            b2b_require(t.image!=EGL_NO_IMAGE_KHR,"Encoder-slot EGLImage import failed");
            glActiveTexture(GL_TEXTURE0);glGenTextures(1,&t.texture);glBindTexture(GL_TEXTURE_2D,t.texture);bind(GL_TEXTURE_2D,t.image);
            glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
            glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
            glGenFramebuffers(1,&t.fbo);glBindFramebuffer(GL_FRAMEBUFFER,t.fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,t.texture,0);
            b2b_require(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"Encoder-slot FBO incomplete");
        }
        glActiveTexture(GL_TEXTURE1);glGenTextures(1,&c->direct_mask);glBindTexture(GL_TEXTURE_2D,c->direct_mask);
        glTexStorage2D(GL_TEXTURE_2D,1,GL_R8,c->width,c->height);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
        std::string frag=warp_fragment;
        // Identical changes to the shader that passed the 840-frame C1B2A audit.
        b2b_replace(frag,"out vec4 pixel;","uniform highp sampler2D support_mask;\nout vec4 pixel;");
        b2b_replace(frag,"void main() {","void main() {\n    if (texelFetch(support_mask, ivec2(gl_FragCoord.xy), 0).r < 0.5) { pixel = vec4(0.0); return; }");
        b2b_replace(frag,"pixel = vec4(color, 1.0);","pixel = vec4(color.bgr, 1.0);");
        // For paired output, the right panel's coordinates are still 0..959 locally.
        if(paired){
            b2b_replace(frag,"uniform highp sampler2D support_mask;","uniform highp sampler2D support_mask;\nuniform highp float panel_x;");
            b2b_replace(frag,"ivec2(gl_FragCoord.xy)","ivec2(gl_FragCoord.xy-vec2(panel_x,0.0))");
            b2b_replace(frag,"gl_FragCoord.xy - vec2(0.5)","gl_FragCoord.xy - vec2(panel_x,0.0) - vec2(0.5)");
        }
        c->direct_program=b2b_program(frag.c_str());glUseProgram(c->direct_program);
        glUniform1i(glGetUniformLocation(c->direct_program,"frame_texture"),0);glUniform1i(glGetUniformLocation(c->direct_program,"support_mask"),1);
        glUniform2f(glGetUniformLocation(c->direct_program,"image_size"),float(c->width),float(c->height));
        c->direct_transform=glGetUniformLocation(c->direct_program,"output_to_source");
        if(paired){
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
        // One compact RGBA8 pixel per 8x8 tile. Red stores integer 0..64 exactly.
        // Count actual stored alpha from the encoder DMA-BUF, not a CPU estimate.
        const char* count_frag=R"GLSL(#version 300 es
precision highp float;
precision highp int;
uniform highp sampler2D rendered;
uniform highp ivec2 dimensions;
uniform highp int count_offset;
out vec4 pixel;
void main(){
    ivec2 base=ivec2(gl_FragCoord.xy)*8;
    int n=0;
    for(int y=0;y<8;++y) for(int x=0;x<8;++x){
        ivec2 p=base+ivec2(x,y);
        if(all(lessThan(p,dimensions)) && texelFetch(rendered,p+ivec2(count_offset,0),0).a>0.5) ++n;
    }
    pixel=vec4(float(n)/255.0,0.0,0.0,1.0);
})GLSL";
        c->count_w=(c->width+7)/8;c->count_h=(c->height+7)/8;
        c->count_bytes.resize(size_t(c->count_w)*c->count_h*4);
        c->count_program=b2b_program(count_frag);glUseProgram(c->count_program);
        glUniform1i(glGetUniformLocation(c->count_program,"rendered"),0);glUniform2i(glGetUniformLocation(c->count_program,"dimensions"),c->width,c->height);
        glUniform1i(glGetUniformLocation(c->count_program,"count_offset"),paired?c->width:0);
        glActiveTexture(GL_TEXTURE0);glGenTextures(1,&c->count_texture);glBindTexture(GL_TEXTURE_2D,c->count_texture);
        glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,c->count_w,c->count_h);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
        glGenFramebuffers(1,&c->count_fbo);glBindFramebuffer(GL_FRAMEBUFFER,c->count_fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,c->count_texture,0);
        b2b_require(c->direct_transform>=0&&glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE&&glGetError()==GL_NO_ERROR,"B2B initialization GL error");
        return EVS_OK;
    }catch(const std::exception& e){return fail(EVS_GL,error,error_size,e.what());}
}
extern "C" int exp_b2b_render(evs_warp* c,unsigned slot,const uint8_t* input,int input_stride,const double* matrix,const uint8_t* support,int support_stride,const uint8_t* raw_panel,int raw_stride,exp_b2b_stats* s,char* error,size_t error_size){
    if(!c||!input||!matrix||!support||!s||c->owner!=std::this_thread::get_id()||!c->direct_program||slot>=c->direct_targets.size())return fail(EVS_INVALID,error,error_size,"Bad B2B render arguments");
    B2BRestore restore{c};
    try{
        b2b_require(input_stride>=c->width*4&&input_stride%4==0&&support_stride>=c->width,"Bad input stride");
        b2b_require(c->direct_paired ? (raw_panel && raw_stride>=c->width*4 && raw_stride%4==0) : !raw_panel,"Paired raw input mismatch");
        GLfloat columns[9]{};b2b_require(matrix_columns(matrix,columns),"Invalid matrix");*s={};
        auto& target=c->direct_targets[slot];
        glUseProgram(c->direct_program);glBindFramebuffer(GL_FRAMEBUFFER,target.fbo);glViewport(c->direct_paired?c->width:0,0,c->width,c->height);
        glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);
        auto t=Clock::now();glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,input_stride/4);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,input);auto u=Clock::now();
        glActiveTexture(GL_TEXTURE1);glBindTexture(GL_TEXTURE_2D,c->direct_mask);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ROW_LENGTH,support_stride);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RED,GL_UNSIGNED_BYTE,support);auto m=Clock::now();
        glUniformMatrix3fv(c->direct_transform,1,GL_FALSE,columns);glDrawArrays(GL_TRIANGLES,0,3);
        if(c->direct_paired){
            glUseProgram(c->raw_panel_program);glViewport(0,0,c->width,c->height);
            glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->raw_panel_texture);
            glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,raw_stride/4);
            glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,raw_panel);
            glDrawArrays(GL_TRIANGLES,0,3);
        }
        auto d=Clock::now();glFinish();auto f=Clock::now();
        b2b_require(glGetError()==GL_NO_ERROR,"B2B warp GL error");
        s->input_upload_ns=elapsed(t,u);s->mask_upload_ns=elapsed(u,m);s->draw_ns=elapsed(m,d);s->gpu_finish_ns=elapsed(d,f);
        glBindFramebuffer(GL_FRAMEBUFFER,c->count_fbo);glViewport(0,0,c->count_w,c->count_h);glUseProgram(c->count_program);
        glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,target.texture);glDrawArrays(GL_TRIANGLES,0,3);
        glPixelStorei(GL_PACK_ALIGNMENT,4);glPixelStorei(GL_PACK_ROW_LENGTH,0);glReadPixels(0,0,c->count_w,c->count_h,GL_RGBA,GL_UNSIGNED_BYTE,c->count_bytes.data());glFinish();
        b2b_require(glGetError()==GL_NO_ERROR,"B2B compact count GL error");
        for(size_t i=0;i<c->count_bytes.size();i+=4){
            unsigned v=c->count_bytes[i];b2b_require(v<=64&&c->count_bytes[i+1]==0&&c->count_bytes[i+2]==0&&c->count_bytes[i+3]==255,"Bad compact tile count");s->valid_pixels+=v;
        }
        b2b_require(s->valid_pixels<=uint64_t(c->width)*c->height,"Count exceeds image");s->count_ns=elapsed(f,Clock::now());
        return EVS_OK;
    }catch(const std::exception& e){return fail(EVS_GL,error,error_size,e.what());}
}
