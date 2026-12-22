// EXP05C2A: isolated rectification parity, no change to the B2B runtime.
#include <opencv2/core.hpp>
#include <opencv2/calib3d.hpp>
#include <opencv2/imgproc.hpp>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <stdexcept>
#include <vector>
#include <string>
#include <cmath>

constexpr int width=960,height=540;
const cv::Size size(width,height);
struct Profile {cv::Matx33d intrinsics; cv::Vec<double,5> distortion;};
struct Rectifier {
    cv::Mat map1_,map2_,invalid_,support_; int safe_border_=0;
    explicit Rectifier(const Profile&);
    cv::Mat apply(const cv::Mat&) const;
};
// Extracted verbatim from verified B2B source by prepare.py.
#include "original_rectifier.inc"
using Clock=std::chrono::steady_clock;
static double ms(Clock::time_point a, Clock::time_point b){return std::chrono::duration<double,std::milli>(b-a).count();}
static void need(bool ok,const std::string& why){if(!ok) throw std::runtime_error(why);}
static void glcheck(const char* where){auto e=glGetError();need(e==GL_NO_ERROR,std::string(where)+" GL error "+std::to_string(e));}
static GLuint compile(GLenum kind,const char* src){GLuint sh=glCreateShader(kind);glShaderSource(sh,1,&src,nullptr);glCompileShader(sh);GLint ok=0;glGetShaderiv(sh,GL_COMPILE_STATUS,&ok);if(!ok){char log[4096]{};glGetShaderInfoLog(sh,sizeof(log),nullptr,log);throw std::runtime_error(log);}return sh;}
static GLuint texture(int unit,GLint internal,GLenum format,GLenum type,const void* data){GLuint t=0;glGenTextures(1,&t);glActiveTexture(GL_TEXTURE0+unit);glBindTexture(GL_TEXTURE_2D,t);glTexStorage2D(GL_TEXTURE_2D,1,internal,width,height);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);if(data)glTexSubImage2D(GL_TEXTURE_2D,0,0,0,width,height,format,type,data);glcheck("texture");return t;}
static const char* vertex=R"GLSL(#version 300 es
void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(2.0*p-1.0,0.0,1.0);}
)GLSL";
static const char* fragment=R"GLSL(#version 300 es
precision highp float;
precision highp int;
uniform highp usampler2D input_tex;
uniform highp isampler2D integer_map;
uniform highp usampler2D fraction_map;
uniform highp usampler2D invalid_map;
out vec4 pixel;
uvec4 sample_zero(ivec2 p){
    if(any(lessThan(p,ivec2(0)))||any(greaterThanEqual(p,textureSize(input_tex,0)))) return uvec4(0u);
    return texelFetch(input_tex,p,0);
}
void main(){
    ivec2 q=ivec2(gl_FragCoord.xy);
    if(texelFetch(invalid_map,q,0).r!=0u){pixel=vec4(0.0);return;}
    ivec2 p=texelFetch(integer_map,q,0).rg;
    uint f=texelFetch(fraction_map,q,0).r;
    uint x=f&31u, y=f>>5u;
    uvec4 sum=sample_zero(p)*(32u-x)*(32u-y)
       +sample_zero(p+ivec2(1,0))*x*(32u-y)
       +sample_zero(p+ivec2(0,1))*(32u-x)*y
       +sample_zero(p+ivec2(1,1))*x*y;
    uvec4 result=(sum+uvec4(512u))>>10u;
    // Logical BGRA bytes are kept in RGBA texture components, like original warp.cpp.
    pixel=vec4(result)/255.0;
}
)GLSL";
int main(int argc,char**argv){try{
    need(argc==4,"usage: probe CALIB_TXT FRAME_COUNT OUT_DIR < decoded.bgra");
    const int n=std::stoi(argv[2]);need(n>0,"invalid frame count");const std::string dir=argv[3];
    Profile p{};std::ifstream cal(argv[1]);for(double& v:p.intrinsics.val)need(bool(cal>>v)&&std::isfinite(v),"K read");for(double& v:p.distortion.val)need(bool(cal>>v)&&std::isfinite(v),"D read");
    cv::setNumThreads(2);Rectifier r(p);
    need(r.map1_.type()==CV_16SC2&&r.map2_.type()==CV_16UC1&&r.invalid_.type()==CV_8UC1,"unexpected maps");
    need(r.map1_.isContinuous()&&r.map2_.isContinuous()&&r.invalid_.isContinuous(),"noncontiguous maps");
    double maxfrac=0;cv::minMaxLoc(r.map2_,nullptr,&maxfrac);need(maxfrac<=1023,"fraction map range");
    for(const auto& item:std::vector<std::pair<std::string,cv::Mat>>{{"map1.bin",r.map1_},{"map2.bin",r.map2_},{"invalid.bin",r.invalid_}}){std::ofstream f(dir+"/"+item.first,std::ios::binary);f.write(reinterpret_cast<const char*>(item.second.data),item.second.total()*item.second.elemSize());need(bool(f),"map dump");}
    std::cout<<"OpenCV="<<CV_VERSION<<" threads="<<cv::getNumThreads()<<" static_invalid_pixels="<<cv::countNonZero(r.invalid_)<<std::endl;
    EGLDisplay d=eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA,EGL_DEFAULT_DISPLAY,nullptr);need(d!=EGL_NO_DISPLAY&&eglInitialize(d,nullptr,nullptr)&&eglBindAPI(EGL_OPENGL_ES_API),"EGL initialization");
    const EGLint ca[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};EGLConfig cfg{};EGLint count=0;need(eglChooseConfig(d,ca,&cfg,1,&count)&&count==1,"EGL config");
    const EGLint pa[]={EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE},ctxa[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};
    EGLSurface surf=eglCreatePbufferSurface(d,cfg,pa);EGLContext ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,ctxa);need(surf!=EGL_NO_SURFACE&&ctx!=EGL_NO_CONTEXT&&eglMakeCurrent(d,surf,surf,ctx),"EGL current");
    const auto* renderer=reinterpret_cast<const char*>(glGetString(GL_RENDERER));need(renderer&&std::string(renderer).find("V3D")!=std::string::npos,"expected V3D");std::cout<<"renderer="<<renderer<<std::endl;
    glPixelStorei(GL_PACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glDisable(GL_DITHER);glViewport(0,0,width,height);
    GLuint in=texture(0,GL_RGBA8UI,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,nullptr);
    GLuint m1=texture(1,GL_RG16I,GL_RG_INTEGER,GL_SHORT,r.map1_.data);
    GLuint m2=texture(2,GL_R16UI,GL_RED_INTEGER,GL_UNSIGNED_SHORT,r.map2_.data);
    GLuint iv=texture(3,GL_R8UI,GL_RED_INTEGER,GL_UNSIGNED_BYTE,r.invalid_.data);
    GLuint target=texture(4,GL_RGBA8,GL_RGBA,GL_UNSIGNED_BYTE,nullptr),fbo=0;
    glGenFramebuffers(1,&fbo);glBindFramebuffer(GL_FRAMEBUFFER,fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,target,0);need(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"rectification FBO incomplete");
    GLuint v=compile(GL_VERTEX_SHADER,vertex),f=compile(GL_FRAGMENT_SHADER,fragment),program=glCreateProgram();glAttachShader(program,v);glAttachShader(program,f);glLinkProgram(program);GLint ok=0;glGetProgramiv(program,GL_LINK_STATUS,&ok);if(!ok){char log[4096]{};glGetProgramInfoLog(program,sizeof(log),nullptr,log);throw std::runtime_error(log);}glUseProgram(program);
    const char* names[]={"input_tex","integer_map","fraction_map","invalid_map"};for(int i=0;i<4;i++){GLint loc=glGetUniformLocation(program,names[i]);need(loc>=0,"missing uniform");glUniform1i(loc,i);}glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,in);glcheck("setup");
    cv::Mat raw(size,CV_8UC4),gpu(size,CV_8UC4);const size_t bytes=raw.total()*raw.elemSize();
    std::ofstream csv(dir+"/frames.csv");need(bool(csv),"CSV open");csv<<"frame_index,cpu_ms,input_upload_ms,draw_ms,finish_ms,gpu_total_no_readback_ms,audit_readback_ms,different_pixels,different_bytes,max_error,abs_sum,squared_sum,invalid_nonzero_bytes,first_bad_x,first_bad_y,first_bad_channel,first_cpu,first_gpu\n"<<std::setprecision(12);
    for(int id=0;id<n;id++){
        need(bool(std::cin.read(reinterpret_cast<char*>(raw.data),bytes)),"partial or missing input frame "+std::to_string(id));
        auto a=Clock::now();cv::Mat ref=r.apply(raw);auto b=Clock::now();need(ref.isContinuous(),"noncontiguous reference");
        glTexSubImage2D(GL_TEXTURE_2D,0,0,0,width,height,GL_RGBA_INTEGER,GL_UNSIGNED_BYTE,raw.data);auto c=Clock::now();glDrawArrays(GL_TRIANGLES,0,3);auto e=Clock::now();glFinish();auto g=Clock::now();glReadPixels(0,0,width,height,GL_RGBA,GL_UNSIGNED_BYTE,gpu.data);auto h=Clock::now();glcheck("frame");
        uint64_t dp=0,db=0,ab=0,sq=0,inv=0;int maxe=0,first=-1;
        for(size_t j=0;j<bytes;j+=4){bool changed=false;for(size_t k=0;k<4;k++){size_t z=j+k;int er=std::abs(int(ref.data[z])-int(gpu.data[z]));if(er){if(first<0)first=int(z);++db;changed=true;}ab+=er;sq+=uint64_t(er)*er;maxe=std::max(maxe,er);if(r.invalid_.data[j/4]&&gpu.data[z])++inv;}dp+=changed;}
        csv<<id<<','<<ms(a,b)<<','<<ms(b,c)<<','<<ms(c,e)<<','<<ms(e,g)<<','<<ms(b,g)<<','<<ms(g,h)<<','<<dp<<','<<db<<','<<maxe<<','<<ab<<','<<sq<<','<<inv<<',';
        if(first<0)csv<<"-1,-1,-1,-1,-1\n";else csv<<(first/4)%width<<','<<(first/4)/width<<','<<first%4<<','<<int(ref.data[first])<<','<<int(gpu.data[first])<<'\n';
        need(bool(csv),"CSV write");if((id+1)%100==0||id+1==n){csv.flush();std::cout<<"Audited "<<id+1<<"/"<<n<<std::endl;}
    }
    char extra;need(!std::cin.get(extra)&&std::cin.eof(),"extra input after expected frames");csv.close();
    glDeleteProgram(program);glDeleteShader(v);glDeleteShader(f);glDeleteFramebuffers(1,&fbo);GLuint textures[]={in,m1,m2,iv,target};glDeleteTextures(5,textures);eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);eglDestroyContext(d,ctx);eglDestroySurface(d,surf);eglTerminate(d);
    return 0;
}catch(const std::exception& e){std::cerr<<"ERROR: "<<e.what()<<std::endl;return 1;}}
