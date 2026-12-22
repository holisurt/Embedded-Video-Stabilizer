// Included at end of copied native/warp.cpp, sharing the existing EGL context.
// Audit only: scratch CMA target is never queued to encoder; compare via CPU mapping.
#include "audit_api.h"
#include <GLES2/gl2ext.h>
#include <linux/dma-heap.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <fcntl.h>
#include <unistd.h>
#include <cerrno>

static void b2a_require(bool v,const char* message){if(!v)throw std::runtime_error(message);}
static void b2a_sync(int fd,uint64_t flags){dma_buf_sync s{};s.flags=flags;int rc;do{rc=ioctl(fd,DMA_BUF_IOCTL_SYNC,&s);}while(rc<0&&(errno==EINTR||errno==EAGAIN));b2a_require(rc==0,"DMA_BUF_IOCTL_SYNC audit failed");}
static void b2a_replace(std::string& s,const std::string& from,const std::string& to){auto p=s.find(from);b2a_require(p!=std::string::npos&&s.find(from,p+from.size())==std::string::npos,"Unexpected original warp shader");s.replace(p,from.size(),to);}
static void b2a_init(evs_warp& c){
    b2a_require(c.width==960&&c.height==540,"Audit only supports validated 960x540");
    const int heap=open("/dev/dma_heap/linux,cma",O_RDWR|O_CLOEXEC);
    b2a_require(heap>=0,"Cannot open CMA heap");
    dma_heap_allocation_data a{};a.len=uint64_t(c.width)*c.height*4;a.fd_flags=O_RDWR|O_CLOEXEC;
    int rc;do{rc=ioctl(heap,DMA_HEAP_IOCTL_ALLOC,&a);}while(rc<0&&errno==EINTR);close(heap);
    b2a_require(rc==0,"CMA alloc failed");c.audit_fd=int(a.fd);c.audit_bytes=size_t(a.len);
    c.audit_map=mmap(nullptr,c.audit_bytes,PROT_READ,MAP_SHARED,c.audit_fd,0);
    b2a_require(c.audit_map!=MAP_FAILED,"CMA audit mmap failed");
    auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>(eglGetProcAddress("eglCreateImageKHR"));
    c.audit_destroy=reinterpret_cast<PFNEGLDESTROYIMAGEKHRPROC>(eglGetProcAddress("eglDestroyImageKHR"));
    auto bind=reinterpret_cast<PFNGLEGLIMAGETARGETTEXTURE2DOESPROC>(eglGetProcAddress("glEGLImageTargetTexture2DOES"));
    b2a_require(create&&c.audit_destroy&&bind,"EGL DMA-BUF import functions unavailable");
    // ABGR8888 little endian = RGBA bytes; same pairing as EXP05C1B1 BGR4.
    constexpr EGLint abgr=EGLint('A'|('B'<<8)|('2'<<16)|('4'<<24));
    EGLint attrs[]={EGL_WIDTH,c.width,EGL_HEIGHT,c.height,EGL_LINUX_DRM_FOURCC_EXT,abgr,EGL_DMA_BUF_PLANE0_FD_EXT,c.audit_fd,EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,EGL_DMA_BUF_PLANE0_PITCH_EXT,c.width*4,EGL_NONE};
    c.audit_image=create(c.display,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,nullptr,attrs);
    b2a_require(c.audit_image!=EGL_NO_IMAGE_KHR,"CMA EGLImage import failed");
    glActiveTexture(GL_TEXTURE0);glGenTextures(1,&c.audit_target);glBindTexture(GL_TEXTURE_2D,c.audit_target);bind(GL_TEXTURE_2D,c.audit_image);
    glGenFramebuffers(1,&c.audit_fbo);glBindFramebuffer(GL_FRAMEBUFFER,c.audit_fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,c.audit_target,0);
    b2a_require(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"CMA FBO incomplete");
    glActiveTexture(GL_TEXTURE1);glGenTextures(1,&c.audit_mask);glBindTexture(GL_TEXTURE_2D,c.audit_mask);
    glTexStorage2D(GL_TEXTURE_2D,1,GL_R8,c.width,c.height);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
    std::string frag=warp_fragment;
    b2a_replace(frag,"out vec4 pixel;","uniform highp sampler2D support_mask;\nout vec4 pixel;");
    b2a_replace(frag,"void main() {","void main() {\n    if (texelFetch(support_mask, ivec2(gl_FragCoord.xy), 0).r < 0.5) { pixel = vec4(0.0); return; }");
    b2a_replace(frag,"pixel = vec4(color, 1.0);","pixel = vec4(color.bgr, 1.0);");
    GLuint vert=compile(GL_VERTEX_SHADER,vertex_src), fs=0;
    try{fs=compile(GL_FRAGMENT_SHADER,frag.c_str());}catch(...){glDeleteShader(vert);throw;}
    c.audit_program=glCreateProgram();glAttachShader(c.audit_program,vert);glAttachShader(c.audit_program,fs);glLinkProgram(c.audit_program);glDeleteShader(vert);glDeleteShader(fs);
    GLint ok=0;glGetProgramiv(c.audit_program,GL_LINK_STATUS,&ok);if(!ok){char msg[2048]{};glGetProgramInfoLog(c.audit_program,sizeof(msg),nullptr,msg);throw std::runtime_error(msg);}
    glUseProgram(c.audit_program);glUniform1i(glGetUniformLocation(c.audit_program,"frame_texture"),0);glUniform1i(glGetUniformLocation(c.audit_program,"support_mask"),1);glUniform2f(glGetUniformLocation(c.audit_program,"image_size"),float(c.width),float(c.height));
    c.audit_transform=glGetUniformLocation(c.audit_program,"output_to_source");
    b2a_require(c.audit_transform>=0&&glGetError()==GL_NO_ERROR,"Audit GL initialization failed");
}
extern "C" int exp_b2a_audit(evs_warp* c,const uint8_t* input,int input_stride,const double* matrix,const uint8_t* support,int support_stride,const uint8_t* ref,int ref_stride,const uint8_t* refmask,int mask_stride,exp_b2a_stats* stats,char* error,size_t error_size){
    if(!c||!input||!matrix||!support||!ref||!refmask||!stats||c->owner!=std::this_thread::get_id())return fail(EVS_INVALID,error,error_size,"Invalid audit arguments");
    // Restore the original program, FBO, texture and pixel-store state after every audit.
    struct Restore{evs_warp* c;~Restore(){glUseProgram(c->program);glBindFramebuffer(GL_FRAMEBUFFER,c->framebuffer);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,0);}} restore{c};
    try{
        b2a_require(input_stride>=c->width*4&&input_stride%4==0&&support_stride>=c->width&&ref_stride>=c->width*4&&mask_stride>=c->width,"Bad audit stride");
        if(!c->audit_program)b2a_init(*c);
        GLfloat columns[9]{};b2a_require(matrix_columns(matrix,columns),"Invalid audit matrix");
        *stats={};
        glUseProgram(c->audit_program);glBindFramebuffer(GL_FRAMEBUFFER,c->audit_fbo);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,c->source);
        auto t=Clock::now();glPixelStorei(GL_UNPACK_ALIGNMENT,4);glPixelStorei(GL_UNPACK_ROW_LENGTH,input_stride/4);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RGBA,GL_UNSIGNED_BYTE,input);auto u=Clock::now();
        glActiveTexture(GL_TEXTURE1);glBindTexture(GL_TEXTURE_2D,c->audit_mask);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ROW_LENGTH,support_stride);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,c->width,c->height,GL_RED,GL_UNSIGNED_BYTE,support);auto m=Clock::now();
        glUniformMatrix3fv(c->audit_transform,1,GL_FALSE,columns);glDrawArrays(GL_TRIANGLES,0,3);auto d=Clock::now();glFinish();auto f=Clock::now();
        b2a_require(glGetError()==GL_NO_ERROR,"Audit render GL error");
        stats->input_upload_ns=elapsed(t,u);stats->mask_upload_ns=elapsed(u,m);stats->draw_ns=elapsed(m,d);stats->finish_ns=elapsed(d,f);
        b2a_sync(c->audit_fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);
        const auto* mem=static_cast<const uint8_t*>(c->audit_map);
        for(int y=0;y<c->height;++y){const auto* got=mem+size_t(y)*c->width*4;const auto* expected=ref+size_t(y)*ref_stride;const auto* expected_mask=refmask+size_t(y)*mask_stride;
            for(int x=0;x<c->width;++x){const auto* a=got+x*4;const auto* b=expected+x*4;const int map[4]={2,1,0,3};bool diff=false;++stats->pixels;
                for(int k=0;k<4;++k){const auto e=uint64_t(std::abs(int(a[k])-int(b[map[k]])));stats->abs_sum+=e;stats->max_error=std::max(stats->max_error,e);if(e){++stats->different_bytes;diff=true;}}
                if(diff)++stats->different_pixels;
                if(a[3]!=expected_mask[x])++stats->mask_mismatch;
                if(a[3])++stats->valid_pixels;
                if(expected_mask[x]==0&&(a[0]||a[1]||a[2]||a[3]))++stats->invalid_nonzero;
            }
        }
        b2a_sync(c->audit_fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);stats->check_ns=elapsed(f,Clock::now());return EVS_OK;
    }catch(const std::exception& e){return fail(EVS_GL,error,error_size,e.what());}
}
