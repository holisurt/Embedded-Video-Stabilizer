#include <ctime>
#include <iomanip>
#include <thread>
#include <cstdint>
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>
#include <GLES2/gl2ext.h>
#include <drm/drm_fourcc.h>
#include <sys/resource.h>
#include <linux/videodev2.h>
#include <linux/dma-heap.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <fcntl.h>
#include <unistd.h>
#include <poll.h>
#include <chrono>
#include <cerrno>
#include <cstring>
#include <iostream>
#include <fstream>
#include <vector>
#include <stdexcept>
#include <algorithm>
#include <string>
using Clock=std::chrono::steady_clock;
static int xio(int fd,unsigned long cmd,void* arg){int r;do{r=ioctl(fd,cmd,arg);}while(r<0&&errno==EINTR);return r;}
static void ck(bool ok,const char* s){if(!ok)throw std::runtime_error(std::string(s)+": "+strerror(errno));}
static void io(int fd,unsigned long cmd,void* arg,const char* s){ck(xio(fd,cmd,arg)==0,s);}
struct Mem{int fd=-1;void* ptr=MAP_FAILED;size_t size=0;~Mem(){if(ptr!=MAP_FAILED)munmap(ptr,size);if(fd>=0)close(fd);} Mem()=default;Mem(const Mem&)=delete;Mem& operator=(const Mem&)=delete;};
struct Device{int fd=-1;~Device(){if(fd>=0)close(fd);}};
static void syncbuf(int fd,unsigned long long flags){dma_buf_sync s{};s.flags=flags;int r;do{r=xio(fd,DMA_BUF_IOCTL_SYNC,&s);}while(r<0&&errno==EAGAIN);ck(r==0,"DMA_BUF_IOCTL_SYNC");}
static void allocate(Mem& m,int heap,size_t len,bool map=true){dma_heap_allocation_data a{};a.len=len;a.fd_flags=O_RDWR|O_CLOEXEC;io(heap,DMA_HEAP_IOCTL_ALLOC,&a,"DMA_HEAP_IOCTL_ALLOC");m.fd=a.fd;m.size=len;if(map){m.ptr=mmap(nullptr,len,PROT_READ|PROT_WRITE,MAP_SHARED,m.fd,0);ck(m.ptr!=MAP_FAILED,"DMA mmap");}}
static double ms(Clock::time_point a,Clock::time_point b){return std::chrono::duration<double,std::milli>(b-a).count();}
static void need(bool ok,const std::string& why){if(!ok)throw std::runtime_error(why);}
static void glcheck(const char* where){auto e=glGetError();need(e==GL_NO_ERROR,std::string(where)+" GL error="+std::to_string(e));}
static GLuint shader(GLenum type,const char* src){GLuint s=glCreateShader(type);glShaderSource(s,1,&src,nullptr);glCompileShader(s);GLint ok=0;glGetShaderiv(s,GL_COMPILE_STATUS,&ok);if(!ok){char log[2048]{};glGetShaderInfoLog(s,sizeof(log),nullptr,log);throw std::runtime_error(log);}return s;}
struct Timing {double upload=0,draw=0,wait=0,read=0,copy=0;};
struct Gpu {
 EGLDisplay d=EGL_NO_DISPLAY;EGLContext ctx=EGL_NO_CONTEXT;EGLSurface surf=EGL_NO_SURFACE;
 PFNEGLDESTROYIMAGEKHRPROC destroy=nullptr;std::vector<EGLImageKHR> images;std::vector<GLuint> tex,fbo;GLuint program=0;GLuint input_tex=0;unsigned w,h,stride;bool direct;std::vector<unsigned char> pixels;
 Gpu(unsigned W,unsigned H,unsigned S,bool D,std::vector<Mem>& raw):w(W),h(H),stride(S),direct(D){
 d=eglGetDisplay(EGL_DEFAULT_DISPLAY);need(d!=EGL_NO_DISPLAY&&eglInitialize(d,nullptr,nullptr),"EGL init");need(eglBindAPI(EGL_OPENGL_ES_API),"eglBindAPI");
 EGLint ca[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES3_BIT,EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};EGLConfig cfg;EGLint count=0;need(eglChooseConfig(d,ca,&cfg,1,&count)&&count>0,"eglChooseConfig");
 EGLint pa[]={EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE};surf=eglCreatePbufferSurface(d,cfg,pa);EGLint ct[]={EGL_CONTEXT_CLIENT_VERSION,3,EGL_NONE};ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,ct);need(surf!=EGL_NO_SURFACE&&ctx!=EGL_NO_CONTEXT&&eglMakeCurrent(d,surf,surf,ctx),"EGL context");
 std::string renderer=reinterpret_cast<const char*>(glGetString(GL_RENDERER));std::cout<<"renderer="<<renderer<<std::endl;need(renderer.find("V3D")!=std::string::npos,"not V3D");
 auto create=reinterpret_cast<PFNEGLCREATEIMAGEKHRPROC>(eglGetProcAddress("eglCreateImageKHR"));destroy=reinterpret_cast<PFNEGLDESTROYIMAGEKHRPROC>(eglGetProcAddress("eglDestroyImageKHR"));auto bind=reinterpret_cast<PFNGLEGLIMAGETARGETTEXTURE2DOESPROC>(eglGetProcAddress("glEGLImageTargetTexture2DOES"));
 if(direct)need(create&&destroy&&bind,"EGLImage entry points missing");
 size_t slots=direct?raw.size():1;tex.resize(slots);fbo.resize(slots);glGenTextures(slots,tex.data());glGenFramebuffers(slots,fbo.data());
 for(size_t i=0;i<slots;i++){glBindTexture(GL_TEXTURE_2D,tex[i]);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);
 if(direct){EGLint attrs[]={EGL_WIDTH,EGLint(w),EGL_HEIGHT,EGLint(h),EGL_LINUX_DRM_FOURCC_EXT,EGLint(DRM_FORMAT_ABGR8888),EGL_DMA_BUF_PLANE0_FD_EXT,raw[i].fd,EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,EGL_DMA_BUF_PLANE0_PITCH_EXT,EGLint(stride),EGL_NONE};auto image=create(d,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,nullptr,attrs);need(image!=EGL_NO_IMAGE_KHR,"EGL output import failed: "+std::to_string(eglGetError()));images.push_back(image);bind(GL_TEXTURE_2D,image);glcheck("output image bind");}else glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,w,h);
 glBindFramebuffer(GL_FRAMEBUFFER,fbo[i]);glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,tex[i],0);need(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"output FBO incomplete");glcheck("FBO setup");}
 const char* vs=R"GLSL(#version 300 es
 void main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.0-1.0,0,1);})GLSL";
 const char* fs=R"GLSL(#version 300 es
 precision highp float;precision highp int;uniform highp sampler2D src;out vec4 color;
 void main(){color=texelFetch(src,ivec2(gl_FragCoord.xy),0).bgra;})GLSL";
 GLuint v=shader(GL_VERTEX_SHADER,vs),f=shader(GL_FRAGMENT_SHADER,fs);program=glCreateProgram();glAttachShader(program,v);glAttachShader(program,f);glLinkProgram(program);GLint ok=0;glGetProgramiv(program,GL_LINK_STATUS,&ok);need(ok,"shader link");glDeleteShader(v);glDeleteShader(f);glUseProgram(program);
 glGenTextures(1,&input_tex);glActiveTexture(GL_TEXTURE0);glBindTexture(GL_TEXTURE_2D,input_tex);glTexStorage2D(GL_TEXTURE_2D,1,GL_RGBA8,w,h);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MAG_FILTER,GL_NEAREST);glUniform1i(glGetUniformLocation(program,"src"),0);glViewport(0,0,w,h);glDisable(GL_DITHER);glPixelStorei(GL_PACK_ALIGNMENT,1);glPixelStorei(GL_UNPACK_ALIGNMENT,1);glcheck("setup");pixels.resize(size_t(w)*h*4);
 }
 Timing render(unsigned i,const std::vector<unsigned char>& input,Mem& m,bool audit){Timing t;auto u=Clock::now();glBindTexture(GL_TEXTURE_2D,input_tex);glTexSubImage2D(GL_TEXTURE_2D,0,0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,input.data());auto a=Clock::now();t.upload=ms(u,a);glBindFramebuffer(GL_FRAMEBUFFER,fbo[direct?i:0]);glDrawArrays(GL_TRIANGLES,0,3);auto b=Clock::now();t.draw=ms(a,b);glFinish();auto c=Clock::now();t.wait=ms(b,c);glcheck("draw completion");
 if(!direct||audit){glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,pixels.data());glcheck("readback");}auto e=Clock::now();if(!direct)t.read=ms(c,e);
 if(audit){for(size_t k=0;k<input.size();k+=4){need(pixels[k]==input[k+2]&&pixels[k+1]==input[k+1]&&pixels[k+2]==input[k]&&pixels[k+3]==input[k+3],"GPU preencode pixel mismatch");}}
 if(!direct){auto start=Clock::now();syncbuf(m.fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);for(unsigned y=0;y<h;y++)memcpy(static_cast<unsigned char*>(m.ptr)+size_t(y)*stride,pixels.data()+size_t(y)*w*4,w*4);syncbuf(m.fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);t.copy=ms(start,Clock::now());}return t;}
 ~Gpu(){if(ctx!=EGL_NO_CONTEXT){glFinish();glDeleteFramebuffers(fbo.size(),fbo.data());glDeleteTextures(tex.size(),tex.data());glDeleteProgram(program);glDeleteTextures(1,&input_tex);for(auto im:images)destroy(d,im);eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);eglDestroyContext(d,ctx);}if(surf!=EGL_NO_SURFACE)eglDestroySurface(d,surf);if(d!=EGL_NO_DISPLAY)eglTerminate(d);}
};
static v4l2_format fmt(unsigned type,unsigned w,unsigned h,unsigned fourcc){v4l2_format f{};f.type=type;f.fmt.pix_mp.width=w;f.fmt.pix_mp.height=h;f.fmt.pix_mp.pixelformat=fourcc;f.fmt.pix_mp.field=V4L2_FIELD_NONE;f.fmt.pix_mp.num_planes=1;return f;}
static unsigned req(int fd,unsigned type,unsigned memory,unsigned n){v4l2_requestbuffers r{};r.type=type;r.memory=memory;r.count=n;io(fd,VIDIOC_REQBUFS,&r,"REQBUFS");return r.count;}
static void capq(int fd,unsigned i){v4l2_buffer b{};v4l2_plane p{};b.type=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(fd,VIDIOC_QBUF,&b,"QBUF CAPTURE");}
int main(int argc,char** argv){try{
 if(argc!=10)throw std::runtime_error("usage: exp05c1b0 WIDTH HEIGHT copy|direct FRAMES OUTPUT.h264 INPUT.bgra paced|unpaced audit|measure legacy|event");
 const std::string scheduler=argv[9]; need(scheduler=="legacy"||scheduler=="event","invalid scheduler"); const bool event=scheduler=="event";
 unsigned w=std::stoul(argv[1]),h=std::stoul(argv[2]),n=std::stoul(argv[4]);std::string mode=argv[3];bool direct=mode=="direct";need(direct||mode=="copy","invalid mode");need(w&&h&&w%2==0&&h%2==0&&n&&n<=10000,"invalid geometry or count");
 unsigned fourcc=v4l2_fourcc('B','G','R','4');
 bool paced=std::string(argv[7])=="paced",audit=std::string(argv[8])=="audit";need(paced||std::string(argv[7])=="unpaced","pace");need(audit||std::string(argv[8])=="measure","mode");std::ifstream input(argv[6],std::ios::binary);need(bool(input),"input open");std::vector<unsigned char> source(size_t(w)*h*4);
 Device heap,dev;heap.fd=open("/dev/dma_heap/linux,cma",O_RDWR|O_CLOEXEC);ck(heap.fd>=0,"open CMA heap");dev.fd=open("/dev/video11",O_RDWR|O_NONBLOCK|O_CLOEXEC);ck(dev.fd>=0,"open encoder");int fd=dev.fd;
 v4l2_capability caps{};io(fd,VIDIOC_QUERYCAP,&caps,"QUERYCAP");std::cout<<"driver="<<caps.driver<<" card="<<caps.card<<std::endl;
 const unsigned OUT=V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE,CAP=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
 auto c=fmt(CAP,w,h,V4L2_PIX_FMT_H264);c.fmt.pix_mp.plane_fmt[0].sizeimage=1024*1024;io(fd,VIDIOC_S_FMT,&c,"S_FMT H264");
 auto o=fmt(OUT,w,h,fourcc);io(fd,VIDIOC_S_FMT,&o,"S_FMT raw");auto& f=o.fmt.pix_mp;if(f.pixelformat!=fourcc||f.num_planes!=1||f.width!=w||f.height!=h)throw std::runtime_error("raw format or visible dimensions changed");
 unsigned stride=f.plane_fmt[0].bytesperline,bytes=f.plane_fmt[0].sizeimage;if(stride<w*4||bytes<size_t(stride)*h)throw std::runtime_error("invalid negotiated stride/size");

 v4l2_streamparm sp{};sp.type=OUT;sp.parm.output.timeperframe.numerator=1;sp.parm.output.timeperframe.denominator=30;io(fd,VIDIOC_S_PARM,&sp,"S_PARM 30fps");
 v4l2_control bitrate{};bitrate.id=V4L2_CID_MPEG_VIDEO_BITRATE;bitrate.value=2000000;io(fd,VIDIOC_S_CTRL,&bitrate,"S_CTRL bitrate");
 auto control=[&](unsigned id,int value,const char* name){v4l2_control ctl{};ctl.id=id;ctl.value=value;int rc=xio(fd,VIDIOC_S_CTRL,&ctl);if(rc<0)std::cout<<name<<" set unavailable: "<<strerror(errno)<<"\n";ctl.value=0;if(xio(fd,VIDIOC_G_CTRL,&ctl)==0){std::cout<<name<<"="<<ctl.value<<"\n";need(ctl.value==value,std::string(name)+" mismatch");}else std::cout<<name<<" read unavailable\n";};
 control(V4L2_CID_MPEG_VIDEO_GOP_SIZE,30,"gop");control(V4L2_CID_MPEG_VIDEO_B_FRAMES,0,"b_frames");
 std::cout<<"colorspace="<<f.colorspace<<" ycbcr_enc="<<unsigned(f.ycbcr_enc)<<" quantization="<<unsigned(f.quantization)<<" xfer_func="<<unsigned(f.xfer_func)<<"\n";
 unsigned no=req(fd,OUT,V4L2_MEMORY_DMABUF,4),nc=req(fd,CAP,V4L2_MEMORY_MMAP,6);if(!no||!nc)throw std::runtime_error("empty queues");
 std::cout<<"format="<<mode<<" size="<<w<<"x"<<h<<" stride="<<stride<<" sizeimage="<<bytes<<" input_slots="<<no<<" output_slots="<<nc<<std::endl;
 std::vector<Mem> raw(no),coded(nc);for(auto& m:raw)allocate(m,heap.fd,bytes,!direct);
 Gpu gpu(w,h,stride,direct,raw);
 for(unsigned i=0;i<nc;++i){v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(fd,VIDIOC_QUERYBUF,&b,"QUERYBUF capture");coded[i].size=p.length;coded[i].ptr=mmap(nullptr,p.length,PROT_READ|PROT_WRITE,MAP_SHARED,fd,p.m.mem_offset);ck(coded[i].ptr!=MAP_FAILED,"mmap capture");capq(fd,i);}
 std::ofstream video(argv[5],std::ios::binary);need(bool(video),"cannot open output");
 std::ofstream ledger(std::string(argv[5])+".csv"),returns(std::string(argv[5])+".returns.csv"),capledger(std::string(argv[5])+".capture.csv");
 need(bool(ledger)&&bool(returns)&&bool(capledger),"cannot open ledgers");
 ledger<<std::setprecision(12)<<"frame_id,slot,file_read_ms,upload_ms,draw_submit_ms,gpu_wait_ms,readback_ms,cpu_copy_sync_ms,qbuf_ms,prepare_total_ms,submit_elapsed_ms,deadline_lateness_ms,start_lateness_ms,busy_slots\n";
 returns<<std::setprecision(12)<<"frame_id,slot,buffer_return_ms,return_elapsed_ms\n";
 capledger<<std::setprecision(12)<<"packet_index,timestamp_us,flags,bytes,capture_elapsed_ms,submit_to_capture_ms\n";
 std::vector<Clock::time_point> queued(no),frame_queued(n);std::vector<unsigned> ids(no);std::vector<bool> busy(no,false);
 unsigned submitted=0,returned=0,packets=0,peak=0;size_t written=0;bool last=false,stop=false;
 auto epoch=Clock::now();
 auto due_for=[&](unsigned id){return epoch+std::chrono::nanoseconds(int64_t(id)*1000000000LL/30);};
 auto submit=[&](unsigned i){
   need(i<no&&!busy[i]&&submitted<n,"submit of occupied slot or extra frame");
   auto due=due_for(submitted);if(paced&&!event)std::this_thread::sleep_until(due);
   auto read_start=Clock::now();input.read(reinterpret_cast<char*>(source.data()),source.size());need(bool(input),"short input frame");auto a=Clock::now();
   auto timing=gpu.render(i,source,raw.at(i),audit);auto z=Clock::now();
   v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.index=i;b.length=1;b.m.planes=&p;b.field=V4L2_FIELD_NONE;
   b.timestamp.tv_sec=submitted/30;b.timestamp.tv_usec=(submitted%30)*1000000/30;p.m.fd=raw[i].fd;p.length=bytes;p.bytesused=bytes;
   io(fd,VIDIOC_QBUF,&b,"QBUF raw DMA-BUF");auto q=Clock::now();queued[i]=q;frame_queued[submitted]=q;ids[i]=submitted;busy[i]=true;
   unsigned occupancy=submitted-returned+1;peak=std::max(peak,occupancy);
   ledger<<submitted<<','<<i<<','<<ms(read_start,a)<<','<<timing.upload<<','<<timing.draw<<','<<timing.wait<<','<<timing.read<<','<<timing.copy<<','<<ms(z,q)<<','<<ms(a,z)<<','<<ms(epoch,q)<<','<<(paced?std::max(0.0,ms(due,q)):0.0)<<','<<(paced?std::max(0.0,ms(due,read_start)):0.0)<<','<<occupancy<<'\n';++submitted;
 };
 auto drain_capture=[&](){bool activity=false;if(last)return activity;
   for(;;){v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.length=1;b.m.planes=&p;
     if(xio(fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)break;ck(false,"DQBUF capture");}
     auto now=Clock::now();if(b.flags&V4L2_BUF_FLAG_ERROR)throw std::runtime_error("capture buffer error");
     if(p.bytesused>coded.at(b.index).size||p.data_offset>p.bytesused)throw std::runtime_error("invalid encoded buffer");
     if(p.bytesused>p.data_offset){auto len=p.bytesused-p.data_offset;video.write(static_cast<char*>(coded[b.index].ptr)+p.data_offset,len);need(bool(video),"encoded write failed");written+=len;
       int64_t ts=int64_t(b.timestamp.tv_sec)*1000000+b.timestamp.tv_usec;int64_t id=(ts*30+500000)/1000000;
       bool matched=id>=0&&id<submitted&&ts==id/30*1000000+(id%30)*1000000/30;
       capledger<<packets<<','<<ts<<','<<b.flags<<','<<len<<','<<ms(epoch,now)<<',';
       if(matched){capledger<<ms(frame_queued[size_t(id)],now);}
       capledger<<'\n';++packets;
     }activity=true;if(b.flags&V4L2_BUF_FLAG_LAST){last=true;break;}capq(fd,b.index);
   }return activity;
 };
 auto drain_raw=[&](){bool activity=false;
   for(;;){v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.length=1;b.m.planes=&p;
     if(xio(fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)break;ck(false,"DQBUF raw");}
     auto now=Clock::now();if(b.flags&V4L2_BUF_FLAG_ERROR)throw std::runtime_error("raw buffer error");need(b.index<no&&busy[b.index],"unexpected raw return");
     returns<<ids[b.index]<<','<<b.index<<','<<ms(queued[b.index],now)<<','<<ms(epoch,now)<<'\n';busy[b.index]=false;++returned;activity=true;
     if(!event&&submitted<n)submit(b.index); // legacy: refill (and possibly sleep) inside DQBUF loop
   }return activity;
 };
 auto cpu0=std::clock();auto begin=Clock::now();epoch=begin;
 // Legacy primes the entire pool at frame cadence. Event mode primes only frame 0.
 for(unsigned i=0;i<(event?1u:no)&&submitted<n;++i)submit(i);
 unsigned t=CAP;io(fd,VIDIOC_STREAMON,&t,"STREAMON capture");t=OUT;io(fd,VIDIOC_STREAMON,&t,"STREAMON raw");auto progress=Clock::now();
 while(submitted<n||!last||returned<submitted){
   bool activity=drain_capture();if(drain_raw())activity=true;
   if(event&&submitted<n&&(!paced||Clock::now()>=due_for(submitted))){
     auto free=std::find(busy.begin(),busy.end(),false);
     if(free!=busy.end()){submit(unsigned(free-busy.begin()));activity=true;}
   }
   if(submitted==n&&!stop){v4l2_encoder_cmd cmd{};cmd.cmd=V4L2_ENC_CMD_STOP;io(fd,VIDIOC_ENCODER_CMD,&cmd,"ENCODER STOP drain");stop=true;activity=true;}
   if(activity){progress=Clock::now();continue;}
   auto now=Clock::now();if(now-progress>std::chrono::seconds(8))throw std::runtime_error("no encoder progress for 8s");
   if(event){
     // Cooperative service loop: never sleep inside dequeue; avoid POLLOUT-ready spin.
     bool pending=returned<submitted||packets<submitted||(stop&&!last);
     auto wake=now+std::chrono::milliseconds(1);
     if(paced&&submitted<n&&std::find(busy.begin(),busy.end(),false)!=busy.end()&&due_for(submitted)>now){
       wake=pending?std::min(wake,due_for(submitted)):due_for(submitted);
     }
     std::this_thread::sleep_until(wake);
   }else{pollfd p{fd,POLLIN|POLLOUT,0};poll(&p,1,50);}
 }
 std::cout<<"scheduler="<<scheduler<<" peak_busy_slots="<<peak<<"/"<<no<<std::endl;
 auto end=Clock::now();auto cpu1=std::clock();t=OUT;io(fd,VIDIOC_STREAMOFF,&t,"STREAMOFF raw");t=CAP;io(fd,VIDIOC_STREAMOFF,&t,"STREAMOFF capture");video.close();ledger.close();returns.close();capledger.close();if(!video||!ledger||!returns||!capledger)throw std::runtime_error("output write failed");double sec=std::chrono::duration<double>(end-begin).count();std::cout<<"submitted="<<submitted<<" returned="<<returned<<" encoded_packets="<<packets<<" bytes="<<written<<" drain_last="<<last<<" elapsed_s="<<sec<<" workload_fps="<<n/sec<<std::endl;
 struct rusage ru{};getrusage(RUSAGE_SELF,&ru);std::cout<<"cpu_pct_one_core="<<100.0*(cpu1-cpu0)/CLOCKS_PER_SEC/sec<<" peak_rss_mib="<<ru.ru_maxrss/1024.0<<" mode="<<mode<<std::endl;
 if(submitted!=n||returned!=n||!last||!written)throw std::runtime_error("incomplete encoding");
 if(audit){std::cout<<"preencode_pixel_audit=PASS frames="<<n<<"\n";}
 std::cout<<"encoder_status=PASS\n";return 0;
}catch(const std::exception& e){std::cerr<<"encoder_status=FAIL: "<<e.what()<<'\n';return 1;}}
