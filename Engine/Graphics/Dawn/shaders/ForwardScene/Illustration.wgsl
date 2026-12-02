// Built-in display pipelines. Input is the composited HDR scene (including transparency).
@group(0) @binding(0) var hdr: texture_2d<f32>;

fn displayColor(p: vec2i) -> vec3f {
    let last = vec2i(textureDimensions(hdr)) - 1;
    let x = max(textureLoad(hdr, clamp(p, vec2i(0), last), 0).rgb, vec3f(0.0)) * 1.2;
    let mapped = saturate(x * (2.51 * x + 0.03) / (x * (2.43 * x + 0.59) + 0.14));
    return pow(mapped, vec3f(1.0 / 2.2));
}

fn luma(rgb: vec3f) -> f32 { return dot(rgb, vec3f(0.2126, 0.7152, 0.0722)); }

fn contour(p: vec2i, center: f32) -> f32 {
    let x = vec2i(1, 0);
    let y = vec2i(0, 1);
    let a = abs(vec2f(luma(displayColor(p+x)), luma(displayColor(p+y))) - center);
    let b = abs(vec2f(luma(displayColor(p-x)), luma(displayColor(p-y))) - center);
    return max(max(a.x, a.y), max(b.x, b.y));
}

@fragment fn DisplayHDR(@builtin(position) pos: vec4f) -> @location(0) vec4f {
    return vec4f(displayColor(vec2i(pos.xy)), 1.0);
}

@fragment fn Monochrome(@builtin(position) pos: vec4f) -> @location(0) vec4f {
    return vec4f(vec3f(luma(displayColor(vec2i(pos.xy)))), 1.0);
}

@fragment fn Comic(@builtin(position) pos: vec4f) -> @location(0) vec4f {
    let p = vec2i(pos.xy);
    let value = luma(displayColor(p));
    let ink = smoothstep(0.045, 0.14, contour(p, value));
    // Rotated screen-tone dots grow into solid ink in the shadows.
    let screen = vec2f(pos.x + pos.y, pos.x - pos.y) / 8.0;
    let radius = 0.73 * (1.0 - value);
    let paper = smoothstep(radius - 0.07, radius + 0.07, length(fract(screen) - 0.5));
    return vec4f(vec3f(0.025 + 0.95 * paper * (1.0 - ink)), 1.0);
}

@fragment fn Anime(@builtin(position) pos: vec4f) -> @location(0) vec4f {
    let p = vec2i(pos.xy);
    let rgb = displayColor(p);
    let value = luma(rgb);
    let band = floor(value * 4.999) * 0.21 + 0.075;
    let color = vec3f(band) + 1.25 * (rgb - value);
    let shade = vec3f(0.83, 0.88, 1.0);
    let highlight = vec3f(1.05, 1.01, 0.96);
    let ink = 0.7 * smoothstep(0.09, 0.23, contour(p, value));
    return vec4f(saturate(color * mix(shade, highlight, value) * (1.0 - ink)), 1.0);
}
