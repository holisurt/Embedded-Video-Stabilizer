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
 require(argc==6,"usage: probe WIDTH HEIGHT upload|system|cma FRAMES CSV");
 int w=std::stoi(argv[1]),h=std::stoi(argv[2]),n=std::stoi(argv[4]);std::string mode=argv[3];require(w>0&&h>0&&n>0,"invalid size/count");require(mode=="upload"||mode=="system"||mode=="cma","bad mode");
 size_t bytes=size_t(w)*h*4;std::vector<unsigned char> src(bytes),out(bytes);
 for(int y=0;y<h;y++)for(int x=0;x<w;x++){size_t i=(size_t(y)*w+x)*4;src[i]=(x*3+y)%256;src[i+1]=(y*5+x)%256;src[i+2]=(x^y)%256;src[i+3]=255;}
 EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);require(d!=EGL_NO_DISPLAY,"eglGetDisplay");require(eglInitialize(d,nullptr,nullptr),"eglInitialize");require(eglBindAPI(EGL_OPENGL_ES_API),"eglBindAPI");
 EGLint ca[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};EGLConfig cfg;EGLint count=0;require(eglChooseConfig(d,ca,&cfg,1,&count)&&count>0,"eglChooseConfig");
 EGLint pa[]={EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE};EGLSurface surf=eglCreatePbufferSurface(d,cfg,pa);require(surf!=EGL_NO_SURFACE,"pbuffer");EGLint ctxa[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};EGLContext ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,ctxa);require(ctx!=EGL_NO_CONTEXT,"eglCreateContext");require(eglMakeCurrent(d,surf,surf,ctx),"eglMakeCurrent");
 std::string renderer=reinterpret_cast<const char*>(glGetString(GL_RENDERER));std::cout<<"renderer="<<renderer<<"\n";require(renderer.find("V3D")!=std::string::npos,"not V3D");
 auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>(eglGetProcAddress("eglCreateImageKHR"));auto destroy=reinterpret_cast<PFNEGLDESTROYIMAGEKHRPROC>(eglGetProcAddress("eglDestroyImageKHR"));auto bind=reinterpret_cast<PFNGLEGLIMAGETARGETTEXTURE2DOESPROC>(eglGetProcAddress("glEGLImageTargetTexture2DOES"));
 GLuint input=0,target=0,fbo=0;glGenTextures(1,&input);glBindTexture(GL_TEXTURE_2D,input);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_S,GL_CLAMP_TO_EDGE);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_WRAP_T,GL_CLAMP_TO_EDGE);
 int fd=-1;EGLImageKHR image=EGL_NO_IMAGE_KHR;double alloc_ms=0,fill_ms=0,import_ms=0;
 if(mode=="upload"){glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA8,w,h,0,GL_RGBA,GL_UNSIGNED_BYTE,nullptr);}else{
 require(create&&destroy&&bind,"EGLImage entry points missing");auto start=Clock::now();const char* heap=mode=="system"?"/dev/dma_heap/system":"/dev/dma_heap/linux,cma";int hf=open(heap,O_RDWR|O_CLOEXEC);require(hf>=0,std::string("heap open: ")+strerror(errno));dma_heap_allocation_data a{};a.len=bytes;a.fd_flags=O_RDWR|O_CLOEXEC;int ret=ioctl(hf,DMA_HEAP_IOCTL_ALLOC,&a);close(hf);require(ret==0,"heap allocation");fd=a.fd;alloc_ms=ms(start,Clock::now());
 start=Clock::now();void* ptr=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0);require(ptr!=MAP_FAILED,"mmap");syncbuf(fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);memcpy(ptr,src.data(),bytes);syncbuf(fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);munmap(ptr,bytes);fill_ms=ms(start,Clock::now());
 EGLint attrs[]={EGL_WIDTH,w,EGL_HEIGHT,h,EGL_LINUX_DRM_FOURCC_EXT,static_cast<EGLint>(DRM_FORMAT_ABGR8888),EGL_DMA_BUF_PLANE0_FD_EXT,fd,EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,EGL_DMA_BUF_PLANE0_PITCH_EXT,w*4,EGL_NONE};start=Clock::now();image=create(d,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,nullptr,attrs);require(image!=EGL_NO_IMAGE_KHR,"eglCreateImageKHR error="+std::to_string(eglGetError()));bind(GL_TEXTURE_2D,image);glcheck("EGLImage bind");import_ms=ms(start,Clock::now());}
 glGenTextures(1,&target);glBindTexture(GL_TEXTURE_2D,target);glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,w,h);glGenFramebuffers(1,&fbo);glBindFramebuffer(GL_FRAMEBUFFER,fbo);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,target,0);require(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"FBO incomplete");
 const char* vs="#version 300 es\nvoid main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.0-1.0,0,1);}";
 const char* fs="#version 300 es\nprecision highp float;precision highp int;uniform highp sampler2D tex;out vec4 color;void main(){color=texelFetch(tex,ivec2(gl_FragCoord.xy),0);}";
 GLuint v=shader(GL_VERTEX_SHADER,vs),f=shader(GL_FRAGMENT_SHADER,fs),p=glCreateProgram();glAttachShader(p,v);glAttachShader(p,f);glLinkProgram(p);GLint linked;glGetProgramiv(p,GL_LINK_STATUS,&linked);require(linked,"program link");glUseProgram(p);glUniform1i(glGetUniformLocation(p,"tex"),0);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,input);glViewport(0,0,w,h);glDisable(GL_DITHER);glPixelStorei(GL_PACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glcheck("setup");
 std::ofstream csv(argv[5]);require(bool(csv),"cannot open CSV");csv<<"frame,upload_submit_ms,draw_submit_ms,readback_ms,total_ms,max_pixel_error,mismatch_channels\n";
 std::vector<double> up,draw,read,total;size_t bad=0;int worst=0;
 for(int i=-20;i<n;i++){auto t0=Clock::now();if(mode=="upload")glTexSubImage2D(GL_TEXTURE_2D,0,0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,src.data());auto t1=Clock::now();glDrawArrays(GL_TRIANGLES,0,3);auto t2=Clock::now();glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,out.data());auto t3=Clock::now();glcheck("render/readback");int maxerr=0;size_t mism=0;for(size_t j=0;j<bytes;j++){int e=std::abs(int(src[j])-int(out[j]));maxerr=std::max(maxerr,e);mism+=e!=0;}if(i>=0){up.push_back(ms(t0,t1));draw.push_back(ms(t1,t2));read.push_back(ms(t2,t3));total.push_back(ms(t0,t3));bad+=mism;worst=std::max(worst,maxerr);csv<<i<<','<<up.back()<<','<<draw.back()<<','<<read.back()<<','<<total.back()<<','<<maxerr<<','<<mism<<'\n';}else require(mism==0,"warmup pixel mismatch");}
 std::cout<<"mode="<<mode<<" resolution="<<w<<"x"<<h<<" frames="<<n<<"\nallocation_ms="<<alloc_ms<<" initial_cpu_fill_ms="<<fill_ms<<" initial_import_ms="<<import_ms<<"\n";
 auto report=[](const char* name,const std::vector<double>& a){std::cout<<name<<" P50="<<pct(a,.5)<<" P95="<<pct(a,.95)<<" P99="<<pct(a,.99)<<" max="<<*std::max_element(a.begin(),a.end())<<" ms\n";};report("upload_submit",up);report("draw_submit",draw);report("readback",read);report("total",total);std::cout<<"mismatch_channels="<<bad<<" max_pixel_error="<<worst<<"\n";
 glDeleteProgram(p);glDeleteShader(v);glDeleteShader(f);glDeleteFramebuffers(1,&fbo);glDeleteTextures(1,&target);glDeleteTextures(1,&input);if(image!=EGL_NO_IMAGE_KHR)destroy(d,image);if(fd>=0)close(fd);eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);eglDestroyContext(d,ctx);eglDestroySurface(d,surf);eglTerminate(d);std::cout<<"status="<<(bad?"FAIL":"PASS")<<"\n";return bad?1:0;
 }catch(const std::exception& e){std::cerr<<"status=FAIL reason="<<e.what()<<"\n";return 1;}
}
