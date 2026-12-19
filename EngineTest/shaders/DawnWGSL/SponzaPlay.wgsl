// The player and orbs share the scene depth, material and normal buffers.
// Keep emission separate so occluded lamps never contribute a screen halo.
struct View {
    view: mat4x4f,
    projection: mat4x4f,
    inverseVP: mat4x4f,
    eye: vec4f,
    jitter: vec4f,
}
@group(0) @binding(0) var<uniform> camera: View;

struct Vertex {
    @builtin(position) clip: vec4f,
    @location(0) normal: vec3f,
    @location(1) color: vec3f,
    @location(2) emission: vec3f,
}

@vertex fn play_vs(@location(0) position: vec3f, @location(1) normal: vec3f,
                   @location(2) color: u32, @location(3) emission: u32) -> Vertex {
    let clip = camera.projection * (camera.view * vec4f(position, 1));
    let radiance = unpack4x8unorm(emission);
    return Vertex(vec4f(clip.xy + camera.jitter.xy * clip.w, clip.zw), normal,
                  unpack4x8unorm(color).rgb, radiance.rgb * f32(emission >> 24u));
}

struct Material {
    @location(0) normal: vec4f,
    @location(1) orm: vec4f,
    @location(2) base: vec4f,
    @location(3) emission: vec4f,
}

@fragment fn play_fs(input: Vertex) -> Material {
    return Material(vec4f(normalize(input.normal) * .5 + .5, 1), vec4f(1, .46, .28, 1),
                    vec4f(input.color, 1), vec4f(input.emission, 1));
}
