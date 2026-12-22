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
static void allocate(Mem& m,int heap,size_t len){dma_heap_allocation_data a{};a.len=len;a.fd_flags=O_RDWR|O_CLOEXEC;io(heap,DMA_HEAP_IOCTL_ALLOC,&a,"DMA_HEAP_IOCTL_ALLOC");m.fd=a.fd;m.size=len;m.ptr=mmap(nullptr,len,PROT_READ|PROT_WRITE,MAP_SHARED,m.fd,0);ck(m.ptr!=MAP_FAILED,"DMA mmap");}
static void fill(Mem& m,unsigned w,unsigned h,unsigned stride,unsigned storage_h,bool nv12,unsigned id){
 syncbuf(m.fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);
 auto* p=static_cast<unsigned char*>(m.ptr);std::memset(p,nv12?128:0,m.size);
 // Eight large grayscale bars encode frame id, with a black/white reference pair.
 for(unsigned y=0;y<h;++y){for(unsigned x=0;x<w;++x){unsigned bar=std::min(9u,x*10/w);bool white=bar==9||(bar>0&&bar<9&&((id>>(bar-1))&1));unsigned char v=white?235:16;if(nv12)p[y*stride+x]=v;else{auto* q=p+y*stride+4*x;q[0]=q[1]=q[2]=v;q[3]=255;}}}
 if(nv12&&size_t(stride)*storage_h<m.size)std::memset(p+size_t(stride)*storage_h,128,m.size-size_t(stride)*storage_h);
 syncbuf(m.fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);
}
static v4l2_format fmt(unsigned type,unsigned w,unsigned h,unsigned fourcc){v4l2_format f{};f.type=type;f.fmt.pix_mp.width=w;f.fmt.pix_mp.height=h;f.fmt.pix_mp.pixelformat=fourcc;f.fmt.pix_mp.field=V4L2_FIELD_NONE;f.fmt.pix_mp.num_planes=1;return f;}
static unsigned req(int fd,unsigned type,unsigned memory,unsigned n){v4l2_requestbuffers r{};r.type=type;r.memory=memory;r.count=n;io(fd,VIDIOC_REQBUFS,&r,"REQBUFS");return r.count;}
static void capq(int fd,unsigned i){v4l2_buffer b{};v4l2_plane p{};b.type=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(fd,VIDIOC_QBUF,&b,"QBUF CAPTURE");}
int main(int argc,char** argv){try{
 if(argc!=6)throw std::runtime_error("usage: exp04d WIDTH HEIGHT NV12|AB24|BGR4 FRAMES OUTPUT.h264");
 unsigned w=std::stoul(argv[1]),h=std::stoul(argv[2]),n=std::stoul(argv[4]);std::string mode=argv[3];bool nv=mode=="NV12";if(!nv&&mode!="AB24"&&mode!="BGR4")throw std::runtime_error("unknown format");if(!w||!h||w%2||h%2||!n||n>256)throw std::runtime_error("invalid geometry or frame count");
 unsigned fourcc=nv?V4L2_PIX_FMT_NV12:mode=="AB24"?v4l2_fourcc('A','B','2','4'):v4l2_fourcc('B','G','R','4');
 Device heap,dev;heap.fd=open("/dev/dma_heap/linux,cma",O_RDWR|O_CLOEXEC);ck(heap.fd>=0,"open CMA heap");dev.fd=open("/dev/video11",O_RDWR|O_NONBLOCK|O_CLOEXEC);ck(dev.fd>=0,"open encoder");int fd=dev.fd;
 v4l2_capability caps{};io(fd,VIDIOC_QUERYCAP,&caps,"QUERYCAP");std::cout<<"driver="<<caps.driver<<" card="<<caps.card<<std::endl;
 const unsigned OUT=V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE,CAP=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
 auto c=fmt(CAP,w,h,V4L2_PIX_FMT_H264);c.fmt.pix_mp.plane_fmt[0].sizeimage=1024*1024;io(fd,VIDIOC_S_FMT,&c,"S_FMT H264");
 auto o=fmt(OUT,w,h,fourcc);io(fd,VIDIOC_S_FMT,&o,"S_FMT raw");auto& f=o.fmt.pix_mp;if(f.pixelformat!=fourcc||f.num_planes!=1||f.width!=w||f.height!=h)throw std::runtime_error("raw format or visible dimensions changed");
 unsigned stride=f.plane_fmt[0].bytesperline,bytes=f.plane_fmt[0].sizeimage;if(stride<w*(nv?1:4)||bytes<size_t(stride)*h*(nv?1.5:1))throw std::runtime_error("invalid negotiated stride/size");
 // For this grayscale NV12 test all bytes outside visible Y are neutral chroma.
 unsigned storage_h=nv?h:bytes/stride;
 v4l2_streamparm sp{};sp.type=OUT;sp.parm.output.timeperframe.numerator=1;sp.parm.output.timeperframe.denominator=30;io(fd,VIDIOC_S_PARM,&sp,"S_PARM 30fps");
 v4l2_control bitrate{};bitrate.id=V4L2_CID_MPEG_VIDEO_BITRATE;bitrate.value=4000000;io(fd,VIDIOC_S_CTRL,&bitrate,"S_CTRL bitrate");
 unsigned no=req(fd,OUT,V4L2_MEMORY_DMABUF,4),nc=req(fd,CAP,V4L2_MEMORY_MMAP,6);if(!no||!nc)throw std::runtime_error("empty queues");
 std::cout<<"format="<<mode<<" size="<<w<<"x"<<h<<" stride="<<stride<<" sizeimage="<<bytes<<" input_slots="<<no<<" output_slots="<<nc<<std::endl;
 std::vector<Mem> raw(no),coded(nc);for(auto& m:raw)allocate(m,heap.fd,bytes);
 for(unsigned i=0;i<nc;++i){v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(fd,VIDIOC_QUERYBUF,&b,"QUERYBUF capture");coded[i].size=p.length;coded[i].ptr=mmap(nullptr,p.length,PROT_READ|PROT_WRITE,MAP_SHARED,fd,p.m.mem_offset);ck(coded[i].ptr!=MAP_FAILED,"mmap capture");capq(fd,i);}
 std::ofstream video(argv[5],std::ios::binary);if(!video)throw std::runtime_error("cannot open output");std::ofstream ledger(std::string(argv[5])+".csv");ledger<<"frame_id,fill_ms,qbuf_ms\n";
 unsigned submitted=0,returned=0,packets=0;size_t written=0;bool last=false,stop=false;
 auto submit=[&](unsigned i){auto a=Clock::now();fill(raw.at(i),w,h,stride,storage_h,nv,submitted);auto z=Clock::now();v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.index=i;b.length=1;b.m.planes=&p;b.field=V4L2_FIELD_NONE;b.timestamp.tv_sec=submitted/30;b.timestamp.tv_usec=(submitted%30)*1000000/30;p.m.fd=raw[i].fd;p.length=bytes;p.bytesused=bytes;io(fd,VIDIOC_QBUF,&b,"QBUF raw DMA-BUF");auto q=Clock::now();ledger<<submitted<<','<<std::chrono::duration<double,std::milli>(z-a).count()<<','<<std::chrono::duration<double,std::milli>(q-z).count()<<'\n';++submitted;};
 auto begin=Clock::now();for(unsigned i=0;i<no&&submitted<n;++i)submit(i);unsigned t=CAP;io(fd,VIDIOC_STREAMON,&t,"STREAMON capture");t=OUT;io(fd,VIDIOC_STREAMON,&t,"STREAMON raw");auto progress=Clock::now();
 while(!last||returned<submitted){bool activity=false;
  for(;;){v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.length=1;b.m.planes=&p;if(xio(fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)break;ck(false,"DQBUF capture");}if(b.flags&V4L2_BUF_FLAG_ERROR)throw std::runtime_error("capture buffer error");if(p.bytesused>coded.at(b.index).size||p.data_offset>p.bytesused)throw std::runtime_error("invalid encoded buffer");if(p.bytesused>p.data_offset){auto len=p.bytesused-p.data_offset;video.write(static_cast<char*>(coded[b.index].ptr)+p.data_offset,len);written+=len;++packets;}activity=true;if(b.flags&V4L2_BUF_FLAG_LAST){last=true;break;}capq(fd,b.index);}
  for(;;){v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.length=1;b.m.planes=&p;if(xio(fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)break;ck(false,"DQBUF raw");}if(b.flags&V4L2_BUF_FLAG_ERROR)throw std::runtime_error("raw buffer error");++returned;activity=true;if(submitted<n)submit(b.index);}
  if(submitted==n&&!stop){v4l2_encoder_cmd cmd{};cmd.cmd=V4L2_ENC_CMD_STOP;io(fd,VIDIOC_ENCODER_CMD,&cmd,"ENCODER STOP drain");stop=true;activity=true;}
  if(activity)progress=Clock::now();else{if(Clock::now()-progress>std::chrono::seconds(8))throw std::runtime_error("no encoder progress for 8s");pollfd p{fd,POLLIN|POLLOUT,0};poll(&p,1,50);}
 }
 auto end=Clock::now();t=OUT;io(fd,VIDIOC_STREAMOFF,&t,"STREAMOFF raw");t=CAP;io(fd,VIDIOC_STREAMOFF,&t,"STREAMOFF capture");video.close();ledger.close();if(!video||!ledger)throw std::runtime_error("output write failed");double sec=std::chrono::duration<double>(end-begin).count();std::cout<<"submitted="<<submitted<<" returned="<<returned<<" encoded_packets="<<packets<<" bytes="<<written<<" drain_last="<<last<<" elapsed_s="<<sec<<" workload_fps="<<n/sec<<std::endl;
 if(submitted!=n||returned!=n||!last||!written)throw std::runtime_error("incomplete encoding");
 std::cout<<"encoder_status=PASS\n";return 0;
}catch(const std::exception& e){std::cerr<<"encoder_status=FAIL: "<<e.what()<<'\n';return 1;}}
