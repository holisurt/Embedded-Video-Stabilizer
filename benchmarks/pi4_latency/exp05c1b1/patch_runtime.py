#!/usr/bin/env python3
"""Fail-closed patch of only the copied render.cpp; no changes to pose/warp."""
from pathlib import Path
import sys
p=Path(sys.argv[1]); s=p.read_text()
def replace(a,b):
    global s
    if s.count(a)!=1:
        raise SystemExit(f'Unexpected source, anchor count {s.count(a)}: {a[:100]!r}')
    s=s.replace(a,b,1)
replace('#include "render.hpp"', '#include "render.hpp"\n#include "dmabuf_encoder.hpp"\n#include <cstdlib>\n#include <memory>')
replace('''    Pipe encoder(encoder_command(output_width, config_.hardware, file, config_.udp),
                 Pipe::Direction::write, config_.output/"encoder.log", config_.output/"encoder-progress.txt");''','''    const char *exp_env = std::getenv("EVS_EXP05C1B1");
    const bool exp_direct = exp_env && std::string(exp_env) == "1";
    std::unique_ptr<Pipe> encoder;
    std::unique_ptr<exp05c1b1::Encoder> direct_encoder;
    if (exp_direct) {
        if (!config_.udp.empty() || config_.paired || config_.stamp || !config_.hardware)
            throw std::runtime_error("EXP05C1B1 requires unstamped stabilized hardware replay");
        direct_encoder = std::make_unique<exp05c1b1::Encoder>(config_.output, output_width, height,
                                                           [] { return now_ns(); });
    } else {
        encoder = std::make_unique<Pipe>(encoder_command(output_width, config_.hardware, file, config_.udp),
                 Pipe::Direction::write, config_.output/"encoder.log", config_.output/"encoder-progress.txt");
    }''')
replace('''            convert(canvas, i420, config_.i420);
            const Ns converted = now_ns();
            i420_ns = converted-composed;
            encoder.write(i420.data, i420.total());
            submitted = now_ns();
            pipe_ns = submitted-converted;''','''            if (direct_encoder) {
                // Keep the exact original CPU canvas, including validity mask.
                // No extra GPU rendering or upload. Return actual QBUF timestamp.
                submitted = direct_encoder->write(canvas.data, canvas.step[0], stats_.submitted);
                pipe_ns = submitted-composed; // candidate: slot wait + BGRA->RGBA copy + QBUF, not a pipe
            } else {
                convert(canvas, i420, config_.i420);
                const Ns converted = now_ns();
                i420_ns = converted-composed;
                encoder->write(i420.data, i420.total());
                submitted = now_ns();
                pipe_ns = submitted-converted;
            }''')
replace('    encoder.finish();','    if (direct_encoder) direct_encoder->finish();\n    else encoder->finish();')
p.write_text(s)
print('Patch PASS: only replay encoder boundary changed')
