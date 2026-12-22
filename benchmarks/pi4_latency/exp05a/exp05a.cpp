#include <cmath>
#include <ctime>
#include <sys/resource.h>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <drm/drm_fourcc.h>
#include <linux/dma-heap.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <fcntl.h>
#include <unistd.h>
#include <algorithm>
#include <chrono>
#include <cerrno>
#include <cstring>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
using Clock=std::chrono::steady_clock;
static double ms(Clock::time_point a,Clock::time_point b){return std::chrono::duration<double,std::milli>(b-a).count();}
static void require(bool ok,const std::string& msg){if(!ok)throw std::runtime_error(msg);}
static void glcheck(const char* s){auto e=glGetError();require(e==GL_NO_ERROR,std::string(s)+" GL error="+std::to_string(e));}
static void syncbuf(int fd,uint64_t flags){dma_buf_sync s{};s.flags=flags;int r;do{r=ioctl(fd,DMA_BUF_IOCTL_SYNC,&s);}while(r<0&&(errno==EINTR||errno==EAGAIN));require(r==0,std::string("DMA_BUF_IOCTL_SYNC: ")+strerror(errno));}
static GLuint shader(GLenum kind,const char* src){GLuint s=glCreateShader(kind);glShaderSource(s,1,&src,nullptr);glCompileShader(s);GLint ok;glGetShaderiv(s,GL_COMPILE_STATUS,&ok);if(!ok){char log[2048]{};glGetShaderInfoLog(s,sizeof(log),nullptr,log);throw std::runtime_error(log);}return s;}
static double pct(std::vector<double> a,double p){std::sort(a.begin(),a.end());double i=(a.size()-1)*p;size_t j=i;return a[j]+(a[std::min(j+1,a.size()-1)]-a[j])*(i-j);}
int main(int argc,char**argv){
 try{
 require(argc==7,"usage: probe WIDTH HEIGHT upload|cma FRAMES CSV DATA_DIR");
 int w=std::stoi(argv[1]),h=std::stoi(argv[2]),n=std::stoi(argv[4]);std::string mode=argv[3];require(w>0&&h>0&&n>0,"invalid size/count");require(mode=="upload"||mode=="cma","bad mode");
 size_t bytes=size_t(w)*h*4;std::vector<unsigned char> src(bytes),out(bytes);
 std::string dir=argv[6]; auto load=[&](const char* name,void* ptr,size_t len){std::ifstream in(dir+"/"+name,std::ios::binary);require(bool(in.read(static_cast<char*>(ptr),len)),std::string("read ")+name);};
 std::vector<float> maps(size_t(w)*h*2);std::vector<unsigned char> mask(size_t(w)*h),reference(bytes),second(bytes),ref2(bytes);
 load("input.bin",src.data(),bytes);load("input2.bin",second.data(),bytes);load("reference.bin",reference.data(),bytes);load("reference2.bin",ref2.data(),bytes);load("maps.bin",maps.data(),maps.size()*sizeof(float));load("mask.bin",mask.data(),mask.size());
 EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);require(d!=EGL_NO_DISPLAY,"eglGetDisplay");require(eglInitialize(d,nullptr,nullptr),"eglInitialize");require(eglBindAPI(EGL_OPENGL_ES_API),"eglBindAPI");
 EGLint ca[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};EGLConfig cfg;EGLint count=0;require(eglChooseConfig(d,ca,&cfg,1,&count)&&count>0,"eglChooseConfig");
 EGLint pa[]={EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE};EGLSurface surf=eglCreatePbufferSurface(d,cfg,pa);require(surf!=EGL_NO_SURFACE,"pbuffer");EGLint ctxa[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};EGLContext ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,ctxa);require(ctx!=EGL_NO_CONTEXT,"eglCreateContext");require(eglMakeCurrent(d,surf,surf,ctx),"eglMakeCurrent");
 std::string renderer=reinterpret_cast<const char*>(glGetString(GL_RENDERER));std::cout<<"renderer="<<renderer<<"\n";require(renderer.find("V3D")!=std::string::npos,"not V3D");
 auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>(eglGetProcAddress("eglCreateImageKHR"));auto destroy=reinterpret_cast<PFNEGLDESTROYIMAGEKHRPROC>(eglGetProcAddress("eglDestroyImageKHR"));auto bind=reinterpret_cast<PFNGLEGLIMAGETARGETTEXTURE2DOESPROC>(eglGetProcAddress("glEGLImageTargetTexture2DOES"));
 GLuint input=0,target=0,fbo=0;glGenTextures(1,&input);glBindTexture(GL_TEXTURE_2D,input);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
 void* mapped=nullptr; int fd=-1;EGLImageKHR image=EGL_NO_IMAGE_KHR;double alloc_ms=0,fill_ms=0,import_ms=0;
 if(mode=="upload"){glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA8,w,h,0,GL_RGBA,GL_UNSIGNED_BYTE,nullptr);}else{
 require(create&&destroy&&bind,"EGLImage entry points missing");auto start=Clock::now();const char* heap=mode=="system"?"/dev/dma_heap/system":"/dev/dma_heap/linux,cma";int hf=open(heap,O_RDWR|O_CLOEXEC);require(hf>=0,std::string("heap open: ")+strerror(errno));dma_heap_allocation_data a{};a.len=bytes;a.fd_flags=O_RDWR|O_CLOEXEC;int ret=ioctl(hf,DMA_HEAP_IOCTL_ALLOC,&a);close(hf);require(ret==0,"heap allocation");fd=a.fd;alloc_ms=ms(start,Clock::now());
 start=Clock::now();void* ptr=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);require(ptr!=MAP_FAILED,"mmap");syncbuf(fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);memcpy(ptr,src.data(),bytes);syncbuf(fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);mapped=ptr;fill_ms=ms(start,Clock::now());
 EGLint attrs[]={EGL_WIDTH,w,EGL_HEIGHT,h,EGL_LINUX_DRM_FOURCC_EXT,static_cast<EGLint>(DRM_FORMAT_ABGR8888),EGL_DMA_BUF_PLANE0_FD_EXT,fd,EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,EGL_DMA_BUF_PLANE0_PITCH_EXT,w*4,EGL_NONE};start=Clock::now();image=create(d,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,nullptr,attrs);require(image!=EGL_NO_IMAGE_KHR,"eglCreateImageKHR error="+std::to_string(eglGetError()));bind(GL_TEXTURE_2D,image);glcheck("EGLImage bind");import_ms=ms(start,Clock::now());}
 glGenTextures(1,&target);glBindTexture(GL_TEXTURE_2D,target);glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,w,h);glGenFramebuffers(1,&fbo);glBindFramebuffer(GL_FRAMEBUFFER,fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,target,0);require(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"FBO incomplete");
 const char* vs="#version 300 es\nvoid main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.0-1.0,0,1);}";
 const char* fs=R"GLSL(#version 300 es
 precision highp float; precision highp int;
 uniform highp sampler2D tex; uniform highp sampler2D coords; uniform highp sampler2D valid;
 out vec4 color;
 vec4 sample0(ivec2 p){ivec2 sz=textureSize(tex,0);if(any(lessThan(p,ivec2(0)))||any(greaterThanEqual(p,sz)))return vec4(0);return texelFetch(tex,p,0);}
 void main(){ivec2 q=ivec2(gl_FragCoord.xy);if(texelFetch(valid,q,0).r<0.5){color=vec4(0);return;}vec2 p=texelFetch(coords,q,0).rg;ivec2 i=ivec2(floor(p));vec2 f=fract(p);color=mix(mix(sample0(i),sample0(i+ivec2(1,0)),f.x),mix(sample0(i+ivec2(0,1)),sample0(i+ivec2(1,1)),f.x),f.y);}
 )GLSL";
 GLuint v=shader(GL_VERTEX_SHADER,vs),f=shader(GL_FRAGMENT_SHADER,fs),p=glCreateProgram();glAttachShader(p,v);glAttachShader(p,f);glLinkProgram(p);GLint linked;glGetProgramiv(p,GL_LINK_STATUS,&linked);require(linked,"program link");glUseProgram(p);glUniform1i(glGetUniformLocation(p,"tex"),0);glUniform1i(glGetUniformLocation(p,"coords"),1);glUniform1i(glGetUniformLocation(p,"valid"),2);GLuint mt[2];glGenTextures(2,mt);glActiveTexture(GL_TEXTURE1);glBindTexture(GL_TEXTURE_2D,mt[0]);glTexImage2D(GL_TEXTURE_2D,0,GL_RG32F,w,h,0,GL_RG,GL_FLOAT,maps.data());glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glActiveTexture(GL_TEXTURE2);glBindTexture(GL_TEXTURE_2D,mt[1]);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glTexImage2D(GL_TEXTURE_2D,0,GL_R8,w,h,0,GL_RED,GL_UNSIGNED_BYTE,mask.data());glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,input);glViewport(0,0,w,h);glDisable(GL_DITHER);glPixelStorei(GL_PACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glcheck("setup");
 std::ofstream csv(argv[5]);require(bool(csv),"cannot open CSV");csv<<"frame,input_update_ms,draw_submit_ms,gpu_wait_ms,readback_ms,total_no_readback_ms,total_ms\n";
 std::vector<double> up,draw,wait,read,total,noread;size_t bad=0,channels=0,invalidbad=0;double abs_sum=0,sq=0;int worst=0;
 auto cpu0=std::clock();auto wall0=Clock::now();
 for(int i=-20;i<n;i++){if(i==0){cpu0=std::clock();wall0=Clock::now();}auto& frame=(i%2==0?src:second);auto& ref=(i%2==0?reference:ref2);auto t0=Clock::now();if(mode=="upload")glTexSubImage2D(GL_TEXTURE_2D,0,0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,frame.data());else{syncbuf(fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);memcpy(mapped,frame.data(),bytes);syncbuf(fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);}auto t1=Clock::now();glDrawArrays(GL_TRIANGLES,0,3);auto t2=Clock::now();glFinish();auto t3=Clock::now();glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,out.data());auto t4=Clock::now();glcheck("rectify");if(i>=0){up.push_back(ms(t0,t1));draw.push_back(ms(t1,t2));wait.push_back(ms(t2,t3));read.push_back(ms(t3,t4));noread.push_back(ms(t0,t3));total.push_back(ms(t0,t4));csv<<i<<','<<up.back()<<','<<draw.back()<<','<<wait.back()<<','<<read.back()<<','<<noread.back()<<','<<total.back()<<'\n';}if(i==0||i==1){for(size_t j=0;j<bytes;j++){int e=std::abs(int(ref[j])-int(out[j]));worst=std::max(worst,e);bad+=e>1;channels++;abs_sum+=e;sq+=e*e;invalidbad+=mask[j/4]==0&&out[j]!=0;}}}
 double cpu=100.0*(std::clock()-cpu0)/CLOCKS_PER_SEC/(ms(wall0,Clock::now())/1000.0);struct rusage ru{};getrusage(RUSAGE_SELF,&ru);
 auto report=[](const char* name,const std::vector<double>& a){std::cout<<name<<" P50="<<pct(a,.5)<<" P95="<<pct(a,.95)<<" P99="<<pct(a,.99)<<" max="<<*std::max_element(a.begin(),a.end())<<" ms\n";};report("input_update",up);report("draw_submit",draw);report("gpu_wait",wait);report("readback",read);report("total_no_readback",noread);report("total",total);
 bool pass=bad==0&&invalidbad==0;std::cout<<"max_error="<<worst<<" channels_error_gt1="<<bad<<" invalid_nonzero_channels="<<invalidbad<<" MAE="<<abs_sum/channels<<" RMSE="<<std::sqrt(sq/channels)<<" PSNR="<<(sq?10*std::log10(255.0*255*channels/sq):INFINITY)<<"\n";std::cout<<"cpu_pct_one_core_with_readback="<<cpu<<" peak_rss_mib="<<ru.ru_maxrss/1024.0<<"\n";
 if(mapped)munmap(mapped,bytes);std::cout<<"status="<<(pass?"PASS":"FAIL")<<"\n";return pass?0:1;
 }catch(const std::exception& e){std::cerr<<"status=FAIL reason="<<e.what()<<"\n";return 1;}
}
