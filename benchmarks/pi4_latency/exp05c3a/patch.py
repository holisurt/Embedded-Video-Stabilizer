#!/usr/bin/env python3
from pathlib import Path
import sys

def patch(s):
    def once(a,b):
        nonlocal s
        if s.count(a)!=1: raise ValueError(f'anchor count {s.count(a)}: {a[:120]!r}')
        s=s.replace(a,b,1)
    once('    const bool gpu_rect = rect_maps && *rect_maps;', '''    const bool gpu_rect = rect_maps && *rect_maps;
    const char* owner_env = std::getenv("EVS_EXP05C3A_OWNED");
    if (owner_env && std::string(owner_env) != "0" && std::string(owner_env) != "1")
        throw std::runtime_error("C3A expected ownership mode 0 or 1");
    const bool owned_raw = owner_env && std::string(owner_env) == "1";
    if (owned_raw && !gpu_rect) throw std::runtime_error("C3A owned RAW requires C2B GPU rectification");''')
    once('    cv::Mat pixels(size, CV_8UC4);', '''    cv::Mat pixels(size, CV_8UC4);
    auto owner_log = output_file(config.output / "raw_ownership.csv");
    owner_log << "frame_id,mode,allocation_ns,decode_ns,attach_ns,prepare_ns,frame_bytes,direct_target\\n";''')
    once('''        const Ns decode_start = now_ns();
        if (!decoder.read(pixels.data, pixels.total()*pixels.elemSize()))
            throw std::runtime_error("Video ended before the next queued camera frame");
        decode_ns += now_ns()-decode_start;''','''        // Each retained frame owns its decoded bytes. No alias to the reusable decoder buffer.
        cv::Mat owned_pixels;
        const Ns alloc_start = now_ns();
        if (owned_raw) owned_pixels.create(size, CV_8UC4);
        const Ns allocation_ns = owned_raw ? now_ns()-alloc_start : 0;
        cv::Mat& decode_target = owned_raw ? owned_pixels : pixels;
        if (!decode_target.isContinuous()) throw std::runtime_error("C3A noncontinuous decode buffer");
        const size_t frame_bytes = decode_target.total()*decode_target.elemSize();
        const Ns decode_start = now_ns();
        if (!decoder.read(decode_target.data, frame_bytes))
            throw std::runtime_error("Video ended before the next queued camera frame");
        const Ns frame_decode_ns = now_ns()-decode_start;
        decode_ns += frame_decode_ns;
        const auto* decoded_data = decode_target.data;''')
    once('''        frame.rectified = gpu_rect ? pixels.clone() : rectifier.apply(pixels);
        frame.rectify_ns = now_ns()-frame.arrival_ns;
        stream.push_frame(std::move(frame));''','''        if (owned_raw) frame.rectified = std::move(owned_pixels);
        else frame.rectified = gpu_rect ? pixels.clone() : rectifier.apply(pixels);
        frame.rectify_ns = now_ns()-frame.arrival_ns;
        const bool direct_target = frame.rectified.data == decoded_data;
        if (owned_raw && (!direct_target || !owned_pixels.empty()))
            throw std::runtime_error("C3A move ownership contract failed");
        if (gpu_rect && !owned_raw && direct_target)
            throw std::runtime_error("C3A clone aliases decoder buffer");
        owner_log << frame.id << ',' << (owned_raw ? "owned" : (gpu_rect ? "clone" : "cpu")) << ','
                  << allocation_ns << ',' << frame_decode_ns << ',' << frame.rectify_ns << ','
                  << allocation_ns+frame.rectify_ns << ',' << frame_bytes << ',' << direct_target << '\\n';
        stream.push_frame(std::move(frame));''')
    return '#include <utility>\n'+s

if __name__=='__main__':
    p=Path(sys.argv[1]); p.write_text(patch(p.read_text())); print('Patch PASS: owned decode destination; clone reference preserved; EOF probe unchanged')
