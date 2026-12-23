#include "warp.h"
#include "embedded.hpp"

#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GLES3/gl3.h>

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <limits>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

struct evs_warp {
    EGLDisplay display = EGL_NO_DISPLAY;
    EGLSurface surface = EGL_NO_SURFACE;
    EGLContext context = EGL_NO_CONTEXT;
    GLuint source = 0, target = 0, framebuffer = 0, program = 0;
#ifdef EVS_PBO_EXPERIMENT
    GLuint pixel_pack = 0;
#endif
    GLint transform = -1;
    int width = 0, height = 0;
    std::thread::id owner = std::this_thread::get_id();
    std::string renderer;
    std::string graphics_info;
    bool current = false;
    struct DirectTarget { EGLImageKHR image=EGL_NO_IMAGE_KHR; GLuint texture=0, fbo=0; };
    std::vector<DirectTarget> direct_targets;
    PFNEGLDESTROYIMAGEKHRPROC direct_destroy=nullptr;
    GLuint direct_mask=0, direct_program=0, count_program=0, count_texture=0, count_fbo=0;
    GLint direct_transform=-1, panel_x=-1;
    bool direct_paired=false;
    GLuint raw_panel_texture=0, raw_panel_program=0;
    int count_w=0,count_h=0;
    std::vector<uint8_t> count_bytes;

    ~evs_warp() {
        if (current) {
            glDeleteProgram(raw_panel_program);
            glDeleteTextures(1,&raw_panel_texture);
            glDeleteProgram(direct_program);
            glDeleteProgram(count_program);
            glDeleteFramebuffers(1,&count_fbo);
            glDeleteTextures(1,&count_texture);
            glDeleteTextures(1,&direct_mask);
            for (auto &t : direct_targets) {
                glDeleteFramebuffers(1,&t.fbo);
                glDeleteTextures(1,&t.texture);
                if (t.image != EGL_NO_IMAGE_KHR && direct_destroy) direct_destroy(display,t.image);
            }
#ifdef EVS_PBO_EXPERIMENT
            glDeleteBuffers(1, &pixel_pack);
#endif
            glDeleteProgram(program);
            glDeleteFramebuffers(1, &framebuffer);
            glDeleteTextures(1, &source);
            glDeleteTextures(1, &target);
            eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
        }
        if (context != EGL_NO_CONTEXT) {
            eglDestroyContext(display, context);
        }
        if (surface != EGL_NO_SURFACE) {
            eglDestroySurface(display, surface);
        }
        if (display != EGL_NO_DISPLAY) {
            eglTerminate(display);
        }
        eglReleaseThread();
    }
};

namespace {

std::atomic_bool in_use{false};

constexpr char vertex_src[] = R"GLSL(#version 300 es
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(2.0*p - 1.0, 0.0, 1.0);
}
)GLSL";

int fail(int code, char *error, size_t count, const char *message) {
    if (error && count) {
        std::snprintf(error, count, "%s", message);
    }
    return code;
}

using Clock = std::chrono::steady_clock;

uint64_t elapsed(Clock::time_point start, Clock::time_point end) {
    return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(end - start).count());
}

GLuint compile(GLenum type, const char *text) {
    const GLuint shader = glCreateShader(type);
    glShaderSource(shader, 1, &text, nullptr);
    glCompileShader(shader);
    GLint ok = GL_FALSE;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char log[1024]{};
        glGetShaderInfoLog(shader, sizeof(log), nullptr, log);
        glDeleteShader(shader);
        throw std::runtime_error(log);
    }
    return shader;
}

void init_program(evs_warp &ctx) {
    const GLuint vert = compile(GL_VERTEX_SHADER, vertex_src);
    GLuint frag = 0;
    try {
        frag = compile(GL_FRAGMENT_SHADER, warp_fragment);
    } catch (...) {
        glDeleteShader(vert);
        throw;
    }
    ctx.program = glCreateProgram();
    glAttachShader(ctx.program, vert);
    glAttachShader(ctx.program, frag);
    glLinkProgram(ctx.program);
    glDeleteShader(vert);
    glDeleteShader(frag);
    GLint linked = 0;
    glGetProgramiv(ctx.program, GL_LINK_STATUS, &linked);
    if (!linked) {
        char log[1024]{};
        glGetProgramInfoLog(ctx.program, sizeof(log), nullptr, log);
        throw std::runtime_error(log);
    }
    glUseProgram(ctx.program);
    ctx.transform = glGetUniformLocation(ctx.program, "output_to_source");
    glUniform1i(glGetUniformLocation(ctx.program, "frame_texture"), 0);
    glUniform2f(glGetUniformLocation(ctx.program, "image_size"),
                static_cast<float>(ctx.width), static_cast<float>(ctx.height));
}

void init_texture(GLuint &texture, int width, int height) {
    glGenTextures(1, &texture);
    glBindTexture(GL_TEXTURE_2D, texture);
    glTexStorage2D(GL_TEXTURE_2D, 1, GL_RGBA8, width, height);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
}

bool init_egl(evs_warp &ctx) {
    ctx.display = eglGetPlatformDisplay(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, nullptr);
    if (ctx.display == EGL_NO_DISPLAY || !eglInitialize(ctx.display, nullptr, nullptr)
        || !eglBindAPI(EGL_OPENGL_ES_API)) {
        return false;
    }
    const EGLint config_attrs[] = {
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE,
    };
    const EGLint context_attrs[] = {EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE};
    const EGLint surface_attrs[] = {EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE};
    EGLConfig config{};
    EGLint count = 0;
    if (!eglChooseConfig(ctx.display, config_attrs, &config, 1, &count) || count != 1) {
        return false;
    }
    ctx.surface = eglCreatePbufferSurface(ctx.display, config, surface_attrs);
    ctx.context = eglCreateContext(ctx.display, config, EGL_NO_CONTEXT, context_attrs);
    if (ctx.surface == EGL_NO_SURFACE || ctx.context == EGL_NO_CONTEXT) {
        return false;
    }
    ctx.current = eglMakeCurrent(ctx.display, ctx.surface, ctx.surface, ctx.context) == EGL_TRUE;
    return ctx.current;
}

bool valid_plane(int width, int height, int stride, size_t length) {
    const auto row_bytes = static_cast<size_t>(width) * 4;
    if (stride < 0 || stride % 4 || static_cast<size_t>(stride) < row_bytes) {
        return false;
    }
    const auto pitch = static_cast<size_t>(stride);
    return length >= row_bytes && static_cast<size_t>(height - 1) <= (length - row_bytes) / pitch;
}

bool matrix_columns(const double *m, GLfloat *columns) {
    if (!std::all_of(m, m + 9, [](double v) { return std::isfinite(v); })) {
        return false;
    }
    double scale = 0;
    for (int i = 0; i < 9; ++i) {
        scale = std::max(scale, std::abs(m[i]));
    }
    if (scale == 0) {
        return false;
    }
    double a[9]{};
    // Preserve ordinary pixel translations while validating the actual
    // float32 coefficients that will reach the shader.
    const double chosen_scale = scale < 1e6 && scale > 1e-6 ? 1.0 : scale;
    for (int i = 0; i < 9; ++i) {
        columns[(i % 3)*3 + i/3] = static_cast<GLfloat>(m[i] / chosen_scale);
        a[i] = static_cast<double>(columns[(i % 3)*3 + i/3]) / (scale / chosen_scale);
    }
    const double determinant = a[0]*(a[4]*a[8] - a[5]*a[7])
        - a[1]*(a[3]*a[8] - a[5]*a[6]) + a[2]*(a[3]*a[7] - a[4]*a[6]);
    return std::abs(determinant) > std::numeric_limits<double>::epsilon();
}

}  // namespace

extern "C" int evs_create(int width, int height, int require_v3d, evs_warp **out,
                          char *error, size_t size) {
    if (!out || width <= 0 || height <= 0 || (require_v3d != 0 && require_v3d != 1)) {
        return fail(EVS_INVALID, error, size, "Invalid context dimensions or policy");
    }
    *out = nullptr;
    if (in_use.exchange(true)) {
        return fail(EVS_INVALID, error, size, "The process already owns a warp context");
    }
    // Release the process lease only after any failed context has been destroyed.
    struct Lease {
        bool transferred = false;
        ~Lease() { if (!transferred) { in_use = false; } }
    } lease;
    try {
        auto ctx = std::make_unique<evs_warp>();
        ctx->width = width;
        ctx->height = height;
        if (!init_egl(*ctx)) {
            char message[100]{};
            std::snprintf(message, sizeof(message), "Surfaceless EGL/GLES3 setup failed (0x%x)", eglGetError());
            return fail(EVS_EGL, error, size, message);
        }
        const auto *renderer = reinterpret_cast<const char *>(glGetString(GL_RENDERER));
        if (!renderer || (require_v3d && !std::strstr(renderer, "V3D"))) {
            return fail(EVS_RENDERER, error, size, renderer ? renderer : "No GLES renderer");
        }
        ctx->renderer = renderer;
        const auto *egl_version = eglQueryString(ctx->display, EGL_VERSION);
        const auto *gl_version = reinterpret_cast<const char *>(glGetString(GL_VERSION));
        if (!egl_version || !gl_version) {
            return fail(EVS_GL, error, size, "Graphics context did not report version strings");
        }
        ctx->graphics_info = std::string("EGL ") + egl_version + " / " + gl_version;
        GLint maximum = 0;
        glGetIntegerv(GL_MAX_TEXTURE_SIZE, &maximum);
        if (width > maximum || height > maximum) {
            return fail(EVS_INVALID, error, size, "Frame exceeds GLES texture limit");
        }
        init_program(*ctx);
        glActiveTexture(GL_TEXTURE0);
        init_texture(ctx->source, width, height);
        init_texture(ctx->target, width, height);
        glGenFramebuffers(1, &ctx->framebuffer);
        glBindFramebuffer(GL_FRAMEBUFFER, ctx->framebuffer);
#ifndef EVS_TEST_MISSING_ATTACHMENT
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, ctx->target, 0);
#endif
        if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE || glGetError()) {
            return fail(EVS_GL, error, size, "Failed to allocate GLES textures or complete framebuffer");
        }
#ifdef EVS_PBO_EXPERIMENT
        glGenBuffers(1, &ctx->pixel_pack);
        glBindBuffer(GL_PIXEL_PACK_BUFFER, ctx->pixel_pack);
        glBufferData(GL_PIXEL_PACK_BUFFER, static_cast<GLsizeiptr>(width)*height*4, nullptr, GL_STREAM_READ);
        if (!ctx->pixel_pack || glGetError() != GL_NO_ERROR) {
            return fail(EVS_GL, error, size, "Could not allocate experiment pixel-pack buffer");
        }
        ctx->graphics_info += " / mapped PBO";
#else
        ctx->graphics_info += " / client readback";
#endif
        GLint extension_count = 0;
        glGetIntegerv(GL_NUM_EXTENSIONS, &extension_count);
        bool timer_supported = false;
        for (GLint i = 0; i < extension_count; ++i) {
            const auto *name = reinterpret_cast<const char *>(glGetStringi(GL_EXTENSIONS, static_cast<GLuint>(i)));
            if (name && std::strcmp(name, "GL_EXT_disjoint_timer_query") == 0) {
                timer_supported = true;
                break;
            }
        }
        ctx->graphics_info += timer_supported ? " / disjoint timer query exposed" : " / no disjoint timer query";
        glViewport(0, 0, width, height);
        glDisable(GL_DITHER);
        glBindTexture(GL_TEXTURE_2D, ctx->source);
        *out = ctx.release();
        lease.transferred = true;
        return EVS_OK;
    } catch (const std::exception &exception) {
        return fail(EVS_GL, error, size, exception.what());
    }
}

extern "C" const char *evs_renderer(const evs_warp *ctx) {
    return ctx ? ctx->renderer.c_str() : nullptr;
}

extern "C" const char *evs_graphics_info(const evs_warp *ctx) {
    return ctx ? ctx->graphics_info.c_str() : nullptr;
}

extern "C" int evs_destroy(evs_warp *ctx) {
    if (!ctx || ctx->owner != std::this_thread::get_id()) {
        return EVS_INVALID;
    }
    delete ctx;
    in_use = false;
    return EVS_OK;
}

extern "C" int evs_process(evs_warp *ctx, uint64_t id, int input_format, const uint8_t *input,
                           size_t input_len, int input_stride, int output_format, uint8_t *output,
                           size_t output_len, int output_stride, const double *matrix, evs_timing *timing,
                           char *error, size_t size) {
    GLfloat columns[9]{};
    if (!ctx || ctx->owner != std::this_thread::get_id() || !input || !output || !matrix || !timing
        || (input_format != EVS_BGRX8888 && input_format != EVS_BGRA8888)
        || output_format != EVS_BGRA8888 || !valid_plane(ctx->width, ctx->height, input_stride, input_len)
        || !valid_plane(ctx->width, ctx->height, output_stride, output_len) || !matrix_columns(matrix, columns)) {
        return fail(EVS_INVALID, error, size, "Invalid frame plane, homography, format or owner thread");
    }
    const auto start = Clock::now();
    glPixelStorei(GL_UNPACK_ROW_LENGTH, input_stride/4);
    glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, ctx->width, ctx->height, GL_RGBA, GL_UNSIGNED_BYTE, input);
    const auto uploaded = Clock::now();
    glUniformMatrix3fv(ctx->transform, 1, GL_FALSE, columns);
    glDrawArrays(GL_TRIANGLES, 0, 3);
    const auto submitted = Clock::now();
#ifdef EVS_PBO_EXPERIMENT
    const size_t row_bytes = static_cast<size_t>(ctx->width)*4;
    const size_t bytes = row_bytes * static_cast<size_t>(ctx->height);
    glPixelStorei(GL_PACK_ROW_LENGTH, 0);
    glReadPixels(0, 0, ctx->width, ctx->height, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
    const auto *mapped = static_cast<const uint8_t *>(
        glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, static_cast<GLsizeiptr>(bytes), GL_MAP_READ_BIT));
    if (!mapped) {
        return fail(EVS_GL, error, size, "Could not map GPU pixel-pack buffer");
    }
    if (row_bytes == static_cast<size_t>(output_stride)) {
        std::memcpy(output, mapped, bytes);
    } else {
        for (int row = 0; row < ctx->height; ++row) {
            std::memcpy(output + static_cast<size_t>(row)*static_cast<size_t>(output_stride),
                        mapped + static_cast<size_t>(row)*row_bytes, row_bytes);
        }
    }
    if (glUnmapBuffer(GL_PIXEL_PACK_BUFFER) != GL_TRUE) {
        return fail(EVS_GL, error, size, "GPU pixel-pack buffer lost contents");
    }
#else
    glPixelStorei(GL_PACK_ROW_LENGTH, output_stride/4);
    glReadPixels(0, 0, ctx->width, ctx->height, GL_RGBA, GL_UNSIGNED_BYTE, output);
#endif
    const auto read = Clock::now();
    if (const auto code = glGetError(); code != GL_NO_ERROR) {
        char message[100]{};
        std::snprintf(message, sizeof(message), "GLES frame processing error (0x%x)", code);
        return fail(EVS_GL, error, size, message);
    }
    *timing = {id, elapsed(start, uploaded), elapsed(uploaded, submitted), elapsed(submitted, read)};
    return EVS_OK;
}

#ifdef EVS_PBO_EXPERIMENT
#include <GLES2/gl2ext.h>
#include <array>
#include <vector>

/* Diagnostic elapsed query around one draw. Client readback is deliberately
 * outside the query and only used as a completion boundary. */
extern "C" int evs_timer_probe(evs_warp *ctx, int count, uint64_t *samples) {
    if (!ctx || ctx->owner != std::this_thread::get_id() || !samples || count <= 0 || count > 1000) {
        return EVS_INVALID;
    }
    const auto begin = reinterpret_cast<PFNGLBEGINQUERYEXTPROC>(eglGetProcAddress("glBeginQueryEXT"));
    const auto end = reinterpret_cast<PFNGLENDQUERYEXTPROC>(eglGetProcAddress("glEndQueryEXT"));
    const auto available = reinterpret_cast<PFNGLGETQUERYOBJECTUIVEXTPROC>(
        eglGetProcAddress("glGetQueryObjectuivEXT"));
    const auto measure = reinterpret_cast<PFNGLGETQUERYOBJECTUI64VEXTPROC>(
        eglGetProcAddress("glGetQueryObjectui64vEXT"));
    if (!begin || !end || !available || !measure
        || ctx->graphics_info.find("disjoint timer query exposed") == std::string::npos) {
        return EVS_GL;
    }
    struct Query {
        GLuint id = 0;
        GLuint restore;
        ~Query() {
            glDeleteQueries(1, &id);
            glBindBuffer(GL_PIXEL_PACK_BUFFER, restore);
        }
    } query{0, ctx->pixel_pack};
    try {
        std::vector<uint8_t> pixels(static_cast<size_t>(ctx->width)*static_cast<size_t>(ctx->height)*4, 93);
        glGenQueries(1, &query.id);
        glBindBuffer(GL_PIXEL_PACK_BUFFER, 0);
        glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
        glPixelStorei(GL_PACK_ROW_LENGTH, 0);
        const GLfloat id[] = {1,0,0, 0,1,0, 0,0,1};
        glUniformMatrix3fv(ctx->transform, 1, GL_FALSE, id);
        glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, ctx->width, ctx->height,
                        GL_RGBA, GL_UNSIGNED_BYTE, pixels.data());
        for (int i = 0; i < count; ++i) {
            GLint disjoint = 0;
            glGetIntegerv(GL_GPU_DISJOINT_EXT, &disjoint);
            begin(GL_TIME_ELAPSED_EXT, query.id);
            glDrawArrays(GL_TRIANGLES, 0, 3);
            end(GL_TIME_ELAPSED_EXT);
            glReadPixels(0, 0, ctx->width, ctx->height, GL_RGBA, GL_UNSIGNED_BYTE, pixels.data());
            GLuint ready = 0;
            available(query.id, GL_QUERY_RESULT_AVAILABLE_EXT, &ready);
            glGetIntegerv(GL_GPU_DISJOINT_EXT, &disjoint);
            GLuint64 duration = 0;
            if (ready && !disjoint) {
                measure(query.id, GL_QUERY_RESULT_EXT, &duration);
            }
            samples[i] = duration;
            if (pixels[0] != 93 || pixels[3] != 255 || glGetError() != GL_NO_ERROR) {
                return EVS_GL;
            }
        }
        return EVS_OK;
    } catch (const std::exception &) {
        return EVS_GL;
    }
}

/* Development probe only. A bounded ring is evaluated outside the live
 * pipeline so its extra buffering cannot change live latency or ownership. */
extern "C" int evs_pbo_ring_probe(evs_warp *ctx, int depth, int count, uint64_t *nanoseconds) {
    if (!ctx || ctx->owner != std::this_thread::get_id() || !nanoseconds
        || depth < 1 || depth > 2 || count < depth || count > 10000) {
        return EVS_INVALID;
    }
    struct Ring {
        std::array<GLuint, 2> buffers{};
        std::array<GLsync, 2> fences{};
        GLuint restore;
        ~Ring() {
            for (auto sync : fences) {
                if (sync) {
                    glDeleteSync(sync);
                }
            }
            glBindBuffer(GL_PIXEL_PACK_BUFFER, restore);
            glDeleteBuffers(2, buffers.data());
        }
    } ring{{}, {}, ctx->pixel_pack};
    try {
        const auto bytes = static_cast<size_t>(ctx->width)*static_cast<size_t>(ctx->height)*4;
        std::vector<uint8_t> source(bytes, 93), destination(bytes);
        glGenBuffers(depth, ring.buffers.data());
        for (int i = 0; i < depth; ++i) {
            glBindBuffer(GL_PIXEL_PACK_BUFFER, ring.buffers[static_cast<size_t>(i)]);
            glBufferData(GL_PIXEL_PACK_BUFFER, static_cast<GLsizeiptr>(bytes), nullptr, GL_STREAM_READ);
        }
        if (glGetError() != GL_NO_ERROR) {
            return EVS_GL;
        }
        const GLfloat identity[] = {1,0,0, 0,1,0, 0,0,1};
        glUniformMatrix3fv(ctx->transform, 1, GL_FALSE, identity);
        glPixelStorei(GL_UNPACK_ROW_LENGTH, 0);
        glPixelStorei(GL_PACK_ROW_LENGTH, 0);
        const auto consume = [&](int id) {
            const auto slot = static_cast<size_t>(id % depth);
            const auto sync = ring.fences[slot];
            if (!sync) {
                return false;
            }
            const auto waited = glClientWaitSync(sync, GL_SYNC_FLUSH_COMMANDS_BIT, 1000000000);
            if (waited != GL_ALREADY_SIGNALED && waited != GL_CONDITION_SATISFIED) {
                return false;
            }
            glDeleteSync(sync);
            ring.fences[slot] = nullptr;
            glBindBuffer(GL_PIXEL_PACK_BUFFER, ring.buffers[slot]);
            const auto *mapped = glMapBufferRange(GL_PIXEL_PACK_BUFFER, 0, static_cast<GLsizeiptr>(bytes),
                                                  GL_MAP_READ_BIT);
            if (!mapped) {
                return false;
            }
            std::memcpy(destination.data(), mapped, bytes);
            return glUnmapBuffer(GL_PIXEL_PACK_BUFFER) == GL_TRUE && destination[0] == id % 251
                && destination[1] == 93 && destination[3] == 255 && destination[bytes-1] == 255;
        };
        const auto start = Clock::now();
        for (int id = 0; id < count; ++id) {
            if (id >= depth && !consume(id-depth)) {
                return EVS_GL;
            }
            source[0] = static_cast<uint8_t>(id % 251);
            glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, ctx->width, ctx->height,
                            GL_RGBA, GL_UNSIGNED_BYTE, source.data());
            glDrawArrays(GL_TRIANGLES, 0, 3);
            const auto slot = static_cast<size_t>(id % depth);
            glBindBuffer(GL_PIXEL_PACK_BUFFER, ring.buffers[slot]);
            glReadPixels(0, 0, ctx->width, ctx->height, GL_RGBA, GL_UNSIGNED_BYTE, nullptr);
            ring.fences[slot] = glFenceSync(GL_SYNC_GPU_COMMANDS_COMPLETE, 0);
        }
        for (int id = count-depth; id < count; ++id) {
            if (!consume(id)) {
                return EVS_GL;
            }
        }
        *nanoseconds = elapsed(start, Clock::now());
        return glGetError() == GL_NO_ERROR ? EVS_OK : EVS_GL;
    } catch (const std::exception &) {
        return EVS_GL;
    }
}
#endif

#include "direct_impl.hpp"
