from pathlib import Path
import sys

def patch(root,w,h):
    root=Path(root)
    def edit(rel,replacements):
        p=root/rel
        assert p.is_file() and not p.is_symlink(),rel
        s=p.read_text()
        for a,b in replacements:
            if s.count(a)!=1:raise ValueError(f'{rel}: expected one anchor, got {s.count(a)}: {a!r}')
            s=s.replace(a,b,1)
        p.write_text(s)
    edit('xyz/main.cpp',[
        ('        cv::setNumThreads(2);','''        if (mode != "replay") throw std::runtime_error("C3B is replay-only, NOT calibrated for live use");
        const char* threads_env = std::getenv("EVS_C3B_THREADS");
        const std::string threads = threads_env ? threads_env : "2";
        if (threads != "1" && threads != "2" && threads != "4") throw std::runtime_error("C3B invalid threads");
        cv::setNumThreads(std::stoi(threads));'''),
        ('const std::string expected_video = "960,540,30/1\\n";',f'const std::string expected_video = "{w},{h},30/1\\n";'),
    ])
    if (w,h)==(960,540):return
    assert (w,h)==(1280,720)
    edit('xyz/pose.hpp',[('inline constexpr int width = 960;','inline constexpr int width = 1280;'),('inline constexpr int height = 540;','inline constexpr int height = 720;')])
    # Retain the original C01 validation and its sealed intrinsics. The resize affine is applied AFTER reading them.
    edit('xyz/io.cpp',[('    profile.intrinsics = mat3(field(sealed.get(), "K"));','''    profile.intrinsics = mat3(field(sealed.get(), "K"));
    // C3B synthetic resize fixture ONLY: half-pixel center coordinate transform.
    const double scale = 4.0/3.0;
    const Mat3 resize{scale,0,(scale-1)*0.5, 0,scale,(scale-1)*0.5, 0,0,1};
    profile.intrinsics = resize * profile.intrinsics;''')])
    edit('direct_impl.hpp',[('c->width==960&&c->height==540','c->width==1280&&c->height==720')])
    edit('xyz/dmabuf_encoder.hpp',[('w==960&&h==540','w==1280&&h==720')])
    # Preserve tight visible pitch and exact buffer-size contract. If driver negotiation differs, fail rather than silently reinterpret padding.

if __name__=='__main__':patch(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
