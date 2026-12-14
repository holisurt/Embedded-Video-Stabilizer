#version 300 es
precision highp float;
uniform highp mat3 output_to_source;
uniform highp vec2 image_size;
uniform highp sampler2D frame_texture;
out vec4 pixel;

void main() {
    // Texture upload and framebuffer readback both start at memory row zero.
    // The lower GL row therefore represents the first, top logical image row.
    vec3 ray = output_to_source * vec3(gl_FragCoord.xy - vec2(0.5), 1.0);
    vec2 source = ray.xy / ray.z;
    const float epsilon = 0.00005;
    if (ray.z == 0.0 || any(isnan(source)) || any(isinf(source)) ||
        any(lessThan(source, vec2(-epsilon))) ||
        any(greaterThan(source, image_size - vec2(1.0 - epsilon)))) {
        pixel = vec4(0.0);
    } else {
        vec2 tc = (source + vec2(0.5)) / image_size;
        // Bytes remain B,G,R in memory across upload, sampling and readback.
        // Alpha carries validity independently of the input padding byte.
        // Exact centers need no filtering. Address them by integer texel
        // index to avoid normalized-coordinate quantization on V3D.
        vec3 color = all(equal(source, floor(source)))
            ? texelFetch(frame_texture, ivec2(source), 0).rgb
            : texture(frame_texture, tc).rgb;
        pixel = vec4(color, 1.0);
    }
}
