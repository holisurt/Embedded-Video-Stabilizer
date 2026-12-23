#pragma once
// EXP05C.1b.1: isolated replay-only CPU canvas -> RGBA CMA -> V4L2 H264.
// No GL or pose changes. One mutex serializes device operations; worker drains both queues.
#include <linux/videodev2.h>
#include <linux/dma-heap.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <fcntl.h>
#include <unistd.h>
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <functional>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>
#include <cerrno>
#include <openssl/sha.h>

namespace exp05c1b1 {
inline int xio(int fd, unsigned long cmd, void* arg) {
    int r; do { r=ioctl(fd,cmd,arg); } while(r<0 && errno==EINTR); return r;
}
inline void need(bool b,const std::string& s){ if(!b) throw std::runtime_error(s); }
inline void io(int fd,unsigned long cmd,void* arg,const char* s){
    if(xio(fd,cmd,arg)<0) throw std::runtime_error(std::string(s)+": "+std::strerror(errno));
}
struct Fd { int fd=-1; ~Fd(){if(fd>=0)close(fd);} Fd()=default; Fd(const Fd&)=delete; Fd& operator=(const Fd&)=delete; };
struct Mem {
    Fd handle; void* ptr=MAP_FAILED; size_t size=0;
    ~Mem(){if(ptr!=MAP_FAILED)munmap(ptr,size);}
    Mem()=default; Mem(const Mem&)=delete; Mem& operator=(const Mem&)=delete;
};
inline void syncbuf(int fd,uint64_t flags){
    dma_buf_sync s{};s.flags=flags;int r;
    do{r=xio(fd,DMA_BUF_IOCTL_SYNC,&s);}while(r<0&&errno==EAGAIN);
    if(r<0)throw std::runtime_error(std::string("DMA_BUF_IOCTL_SYNC: ")+std::strerror(errno));
}
class Encoder {
    using Ns=int64_t;
    static constexpr unsigned OUT=V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE,CAP=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
    std::function<Ns()> now;
    unsigned w,h,stride=0,bytes=0,no=0,nc=0;
    // Device is destroyed before mapped buffers on constructor failure.
    std::vector<Mem> raw,coded;
    Fd heap,dev;
    std::ofstream video,submit_log,return_log,capture_log,log,audit_log;
    std::function<void(const uint8_t*,size_t)> packet_sink;
    bool audit=false;
    void hash_slot(const Mem& m,size_t index){
        need(m.ptr!=MAP_FAILED,"Audit requires mapped encoder slot");
        unsigned char digest[SHA256_DIGEST_LENGTH];
        need(SHA256(static_cast<const unsigned char*>(m.ptr),bytes,digest)!=nullptr,"SHA256 failed");
        static constexpr char hex[]="0123456789abcdef";
        audit_log<<index<<',';
        for(auto b:digest) audit_log<<hex[b>>4]<<hex[b&15];
        audit_log<<'\n';need(bool(audit_log),"Audit hash write failed");
    }
    std::vector<bool> busy;
    std::vector<bool> reserved;
    const std::thread::id producer=std::this_thread::get_id();
    std::vector<size_t> ids;
    std::vector<Ns> queued;
    std::mutex mutex;
    std::condition_variable cv;
    std::thread worker;
    std::exception_ptr failure;
    size_t submitted=0,returned=0,packets=0,peak=0;
    bool started=false,last=false,stop=false,abort=false,finished=false;
    static v4l2_format fmt(unsigned type,unsigned W,unsigned H,unsigned fourcc){
        v4l2_format f{};f.type=type;f.fmt.pix_mp.width=W;f.fmt.pix_mp.height=H;f.fmt.pix_mp.pixelformat=fourcc;f.fmt.pix_mp.field=V4L2_FIELD_NONE;f.fmt.pix_mp.num_planes=1;return f;
    }
    unsigned req(unsigned type,unsigned memory,unsigned count){
        v4l2_requestbuffers r{};r.type=type;r.memory=memory;r.count=count;io(dev.fd,VIDIOC_REQBUFS,&r,"REQBUFS");return r.count;
    }
    void capq(unsigned i){
        v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(dev.fd,VIDIOC_QBUF,&b,"QBUF capture");
    }
    void control(unsigned id,int value,const char* name){
        v4l2_control c{};c.id=id;c.value=value;io(dev.fd,VIDIOC_S_CTRL,&c,name);io(dev.fd,VIDIOC_G_CTRL,&c,name);need(c.value==value,std::string(name)+" mismatch");log<<name<<'='<<c.value<<'\n';
    }
    void check_failure(){if(failure)std::rethrow_exception(failure);}
    void streamon(){unsigned t=CAP;io(dev.fd,VIDIOC_STREAMON,&t,"STREAMON capture");t=OUT;io(dev.fd,VIDIOC_STREAMON,&t,"STREAMON raw");started=true;}
    void drain_capture(){
        if(last)return;
        for(;;){
            v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.length=1;b.m.planes=&p;
            if(xio(dev.fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)return;throw std::runtime_error("DQBUF capture: "+std::string(std::strerror(errno)));}
            const Ns t=now();need(!(b.flags&V4L2_BUF_FLAG_ERROR),"capture error flag");
            need(b.index<nc&&p.bytesused<=coded[b.index].size&&p.data_offset<=p.bytesused,"capture bounds");
            if(p.bytesused>p.data_offset){
                const int64_t ts=int64_t(b.timestamp.tv_sec)*1000000+b.timestamp.tv_usec;
                const int64_t id=(ts*30+500000)/1000000;
                need(id>=0&&size_t(id)==packets&&size_t(id)<queued.size()&&ts==id/30*1000000+id%30*1000000/30,"unexpected H264 timestamp/order (standalone parameter-set packets unsupported)");
                const auto len=p.bytesused-p.data_offset;
                video.write(static_cast<char*>(coded[b.index].ptr)+p.data_offset,len);need(bool(video),"H264 write failed");
                if(packet_sink)packet_sink(static_cast<const uint8_t*>(coded[b.index].ptr)+p.data_offset,len);
                capture_log<<id<<','<<ts<<','<<t<<','<<queued[id]<<','<<t-queued[id]<<','<<len<<','<<b.flags<<'\n';++packets;
            }
            if(b.flags&V4L2_BUF_FLAG_LAST){last=true;break;}
            capq(b.index);
        }
    }
    // Never enqueue, render, or wait for frame cadence inside either drain loop.
    void drain_raw(){
        for(;;){
            v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.length=1;b.m.planes=&p;
            if(xio(dev.fd,VIDIOC_DQBUF,&b)<0){if(errno==EAGAIN||errno==EPIPE)return;throw std::runtime_error("DQBUF raw: "+std::string(std::strerror(errno)));}
            const Ns t=now();need(!(b.flags&V4L2_BUF_FLAG_ERROR)&&b.index<no&&busy[b.index],"unexpected raw return");
            auto id=ids[b.index];return_log<<id<<','<<b.index<<','<<t<<','<<t-queued[id]<<'\n';busy[b.index]=false;++returned;
        }
    }
    void run() noexcept {
        std::unique_lock<std::mutex> lock(mutex);
        try{
            while(!abort){
                if(started){drain_capture();drain_raw();cv.notify_all();}
                if(stop&&last&&returned==submitted){finished=true;cv.notify_all();return;}
                if(started&&(returned<submitted||packets<submitted||stop))cv.wait_for(lock,std::chrono::milliseconds(1));
                else cv.wait(lock);
            }
        }catch(...){failure=std::current_exception();cv.notify_all();}
    }
    void shutdown() noexcept {
        {std::lock_guard<std::mutex> lock(mutex);abort=true;cv.notify_all();}
        if(worker.joinable())worker.join();
        if(dev.fd>=0){unsigned t=OUT;xio(dev.fd,VIDIOC_STREAMOFF,&t);t=CAP;xio(dev.fd,VIDIOC_STREAMOFF,&t);close(dev.fd);dev.fd=-1;}
    }
public:
    Encoder(const std::filesystem::path& dir,unsigned W,unsigned H,std::function<Ns()> clock,bool map_raw=true,
            std::function<void(const uint8_t*,size_t)> sink={},bool hash_audit=false):now(std::move(clock)),w(W),h(H),packet_sink(std::move(sink)),audit(hash_audit){
        need((w==960||w==1920)&&h==540,"DEMO04 requires 960x540 per panel");
        if(audit){need(map_raw,"Audit requires CPU mapping");audit_log.open(dir/"preencode_sha256.csv");need(bool(audit_log),"open audit hash ledger");audit_log<<"output_index,sha256\n";}
        video.open(dir/"stabilized.h264",std::ios::binary);submit_log.open(dir/"dmabuf_submit.csv");return_log.open(dir/"dmabuf_return.csv");capture_log.open(dir/"dmabuf_capture.csv");log.open(dir/"encoder.log");
        need(video&&submit_log&&return_log&&capture_log&&log,"open encoder outputs");
        submit_log<<"output_index,slot,copy_ns,slot_wait_ns,qbuf_ns,submitted_ns,busy_slots\n";
        return_log<<"output_index,slot,returned_ns,buffer_return_ns\n";
        capture_log<<"output_index,timestamp_us,capture_ns,submitted_ns,submit_to_capture_ns,bytes,flags\n";
        heap.fd=open("/dev/dma_heap/linux,cma",O_RDWR|O_CLOEXEC);need(heap.fd>=0,"open CMA heap");
        dev.fd=open("/dev/video11",O_RDWR|O_NONBLOCK|O_CLOEXEC);need(dev.fd>=0,"open encoder /dev/video11");
        v4l2_capability caps{};io(dev.fd,VIDIOC_QUERYCAP,&caps,"QUERYCAP");log<<"driver="<<caps.driver<<" card="<<caps.card<<'\n';need(std::string(reinterpret_cast<char*>(caps.driver))=="bcm2835-codec","wrong encoder driver");
        auto c=fmt(CAP,w,h,V4L2_PIX_FMT_H264);c.fmt.pix_mp.plane_fmt[0].sizeimage=1024*1024;io(dev.fd,VIDIOC_S_FMT,&c,"S_FMT H264");need(c.fmt.pix_mp.pixelformat==V4L2_PIX_FMT_H264&&c.fmt.pix_mp.num_planes==1,"capture negotiation");
        const auto fourcc=v4l2_fourcc('B','G','R','4');auto o=fmt(OUT,w,h,fourcc);io(dev.fd,VIDIOC_S_FMT,&o,"S_FMT BGR4");auto& f=o.fmt.pix_mp;
        need(f.pixelformat==fourcc&&f.num_planes==1&&f.width==w&&f.height==h,"raw negotiation");stride=f.plane_fmt[0].bytesperline;bytes=f.plane_fmt[0].sizeimage;need(stride>=w*4&&bytes>=size_t(stride)*h,"raw size/stride");
        v4l2_streamparm sp{};sp.type=OUT;sp.parm.output.timeperframe.numerator=1;sp.parm.output.timeperframe.denominator=30;io(dev.fd,VIDIOC_S_PARM,&sp,"S_PARM 30fps");need(sp.parm.output.timeperframe.numerator>0&&sp.parm.output.timeperframe.denominator==30*sp.parm.output.timeperframe.numerator,"fps negotiation");
        control(V4L2_CID_MPEG_VIDEO_BITRATE,2000000*(w/960),"bitrate");control(V4L2_CID_MPEG_VIDEO_GOP_SIZE,30,"gop");control(V4L2_CID_MPEG_VIDEO_B_FRAMES,0,"b_frames");
        no=req(OUT,V4L2_MEMORY_DMABUF,4);nc=req(CAP,V4L2_MEMORY_MMAP,6);need(no&&nc,"empty buffer pools");
        // Fixed size vectors: Mem is noncopyable/nonmovable.
        raw=std::vector<Mem>(no);coded=std::vector<Mem>(nc);busy.assign(no,false);reserved.assign(no,false);ids.resize(no);queued.reserve(10000);
        for(auto& m:raw){dma_heap_allocation_data a{};a.len=bytes;a.fd_flags=O_RDWR|O_CLOEXEC;io(heap.fd,DMA_HEAP_IOCTL_ALLOC,&a,"DMA_HEAP_IOCTL_ALLOC");m.handle.fd=a.fd;m.size=bytes;if(map_raw){m.ptr=mmap(nullptr,bytes,PROT_READ|PROT_WRITE,MAP_SHARED,m.handle.fd,0);need(m.ptr!=MAP_FAILED,"CMA mmap");}}
        for(unsigned i=0;i<nc;++i){v4l2_buffer b{};v4l2_plane p{};b.type=CAP;b.memory=V4L2_MEMORY_MMAP;b.index=i;b.length=1;b.m.planes=&p;io(dev.fd,VIDIOC_QUERYBUF,&b,"QUERYBUF capture");coded[i].size=p.length;coded[i].ptr=mmap(nullptr,p.length,PROT_READ|PROT_WRITE,MAP_SHARED,dev.fd,p.m.mem_offset);need(coded[i].ptr!=MAP_FAILED,"capture mmap");capq(i);}
        log<<"input=BGR4 width="<<w<<" height="<<h<<" stride="<<stride<<" sizeimage="<<bytes<<" raw_slots="<<no<<" capture_slots="<<nc<<" colorspace="<<f.colorspace<<" ycbcr="<<unsigned(f.ycbcr_enc)<<" range="<<unsigned(f.quantization)<<'\n';log.flush();
        worker=std::thread([this]{run();});
    }
    Encoder(const Encoder&)=delete;Encoder& operator=(const Encoder&)=delete;
    ~Encoder(){shutdown();}
    Ns write(const uint8_t* bgra,size_t step,size_t output_index){
        const Ns begin=now();std::unique_lock<std::mutex> lock(mutex);
        need(!stop&&output_index==submitted&&step>=w*4&&producer==std::this_thread::get_id(),"invalid frame submit");
        need(cv.wait_for(lock,std::chrono::seconds(8),[&]{return failure||std::find(busy.begin(),busy.end(),false)!=busy.end();}),"no free DMA-BUF for 8s");check_failure();
        unsigned i=unsigned(std::find(busy.begin(),busy.end(),false)-busy.begin());auto& m=raw[i];need(m.ptr!=MAP_FAILED&&!reserved[i],"CPU write without mapped free slot");const Ns copy_start=now();
        syncbuf(m.handle.fd,DMA_BUF_SYNC_START|(audit?DMA_BUF_SYNC_RW:DMA_BUF_SYNC_WRITE));
        // EXP04E2/05C1 pairing: BGR4 expects byte sequence R,G,B,A. Keep original BGRA canvas intact.
        for(unsigned y=0;y<h;++y){auto* src=bgra+size_t(y)*step;auto* dst=static_cast<uint8_t*>(m.ptr)+size_t(y)*stride;
            for(unsigned x=0;x<w;++x){dst[4*x]=src[4*x+2];dst[4*x+1]=src[4*x+1];dst[4*x+2]=src[4*x];dst[4*x+3]=src[4*x+3];}
            if(stride>w*4)std::memset(dst+w*4,0,stride-w*4);
        }
        if(bytes>size_t(stride)*h)std::memset(static_cast<uint8_t*>(m.ptr)+size_t(stride)*h,0,bytes-size_t(stride)*h);
        if(audit)hash_slot(m,output_index);
        syncbuf(m.handle.fd,DMA_BUF_SYNC_END|(audit?DMA_BUF_SYNC_RW:DMA_BUF_SYNC_WRITE));const Ns copy_end=now();
        v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.index=i;b.length=1;b.m.planes=&p;b.field=V4L2_FIELD_NONE;
        b.timestamp.tv_sec=submitted/30;b.timestamp.tv_usec=(submitted%30)*1000000/30;p.m.fd=m.handle.fd;p.length=bytes;p.bytesused=bytes;
        io(dev.fd,VIDIOC_QBUF,&b,"QBUF DMA-BUF");const Ns q=now();queued.push_back(q);ids[i]=submitted;busy[i]=true;++submitted;size_t occupancy=submitted-returned;peak=std::max(peak,occupancy);
        submit_log<<output_index<<','<<i<<','<<copy_end-copy_start<<','<<copy_start-begin<<','<<q-copy_end<<','<<q<<','<<occupancy<<'\n';
        if(!started)streamon();
        cv.notify_all();return q;
    }
    std::vector<int> raw_fds() const { std::vector<int> v;for(const auto& m:raw)v.push_back(m.handle.fd);return v; }
    unsigned raw_pitch() const {return stride;}
    unsigned raw_size() const {return bytes;}
    // Render callback runs OUTSIDE device mutex; worker can drain during GL execution.
    // Only render-lane producer may acquire a slot. No submission on callback failure.
    Ns write_gpu(size_t output_index,const std::function<void(unsigned,int,const void*,unsigned)>& render){
        const Ns begin=now();std::unique_lock<std::mutex> lock(mutex);
        need(producer==std::this_thread::get_id()&&!stop&&output_index==submitted,"invalid GPU frame submit");
        auto free_slot=[&](){
            // Audit rotates through all four mapped slots; timed path keeps B1 first-free policy.
            unsigned preferred=static_cast<unsigned>(submitted%no);
            if(raw[0].ptr!=MAP_FAILED&&!busy[preferred]&&!reserved[preferred])return preferred;
            for(unsigned i=0;i<no;++i)if(!busy[i]&&!reserved[i])return i;
            return no;
        };
        need(cv.wait_for(lock,std::chrono::seconds(8),[&]{return failure||free_slot()!=no;}),"no free GPU slot for 8s");check_failure();
        unsigned i=free_slot();reserved[i]=true;auto& m=raw[i];const Ns acquired=now();lock.unlock();
        try{render(i,m.handle.fd,m.ptr==MAP_FAILED?nullptr:m.ptr,stride);
            if(audit){syncbuf(m.handle.fd,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);hash_slot(m,output_index);syncbuf(m.handle.fd,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);}
        }catch(...){lock.lock();reserved[i]=false;cv.notify_all();throw;}
        const Ns ready=now();lock.lock();check_failure();need(!busy[i]&&reserved[i]&&!stop,"GPU slot ownership violated");
        v4l2_buffer b{};v4l2_plane p{};b.type=OUT;b.memory=V4L2_MEMORY_DMABUF;b.index=i;b.length=1;b.m.planes=&p;b.field=V4L2_FIELD_NONE;
        b.timestamp.tv_sec=submitted/30;b.timestamp.tv_usec=(submitted%30)*1000000/30;p.m.fd=m.handle.fd;p.length=bytes;p.bytesused=bytes;
        io(dev.fd,VIDIOC_QBUF,&b,"QBUF GPU DMA-BUF");const Ns q=now();queued.push_back(q);ids[i]=submitted;reserved[i]=false;busy[i]=true;++submitted;size_t occupancy=submitted-returned;peak=std::max(peak,occupancy);
        submit_log<<output_index<<','<<i<<",0,"<<acquired-begin<<','<<q-ready<<','<<q<<','<<occupancy<<'\n';
        if(!started)streamon();
        cv.notify_all();return q;
    }
    void finish(){
        {std::unique_lock<std::mutex> lock(mutex);check_failure();need(started&&submitted>0,"no frames");v4l2_encoder_cmd cmd{};cmd.cmd=V4L2_ENC_CMD_STOP;io(dev.fd,VIDIOC_ENCODER_CMD,&cmd,"ENCODER STOP");stop=true;cv.notify_all();
        need(cv.wait_for(lock,std::chrono::seconds(15),[&]{return finished||failure;}),"encoder drain timeout");check_failure();need(last&&returned==submitted&&packets==submitted,"incomplete encoder ledger");}
        if(worker.joinable())worker.join();
        unsigned t=OUT;io(dev.fd,VIDIOC_STREAMOFF,&t,"STREAMOFF raw");t=CAP;io(dev.fd,VIDIOC_STREAMOFF,&t,"STREAMOFF capture");
        log<<"submitted="<<submitted<<" returned="<<returned<<" encoded_packets="<<packets<<" peak_busy_slots="<<peak<<" drain_last="<<last<<"\nencoder_status=PASS\n";
        if(audit){audit_log.close();need(bool(audit_log),"audit flush failed");}
        video.close();submit_log.close();return_log.close();capture_log.close();log.close();need(video&&submit_log&&return_log&&capture_log&&log,"encoder output flush failed");
    }
};
} // namespace exp05c1b1
