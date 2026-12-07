// Simple GBuffer raster shader for Dawn World GI two-room & multi-light scenes.
// Vertex layout matches 32-byte stride: pos(vec3@0), color/unused(u32@12), normal(vec3@16..28)?
// Wait: we use a dedicated clean 32-byte layout for procedural boxes:
//   location(0) position: vec3<f32> (offset 0)
//   location(1) normal:   vec3<f32> (offset 12)
//   location(2) uv:       vec2<f32> (offset 24)
// And a uniform buffer with VP + per-object linear albedo/ORM.

struct GBufferUniform {
    vp: mat4x4<f32>,
    albedoRoughness: vec4<f32>, // rgb = linear albedo, a = roughness
    metallicPad: vec4<f32>,     // x = metallic
}

@group(0) @binding(0) var<uniform> u: GBufferUniform;

struct VsOut {
    @builtin(position) pos: vec4<f32>,
    @location(0) worldNormal: vec3<f32>,
}

@vertex
fn gbuf_vs(@location(0) position: vec3<f32>, @location(1) normal: vec3<f32>) -> VsOut {
    var out: VsOut;
    out.pos = u.vp * vec4<f32>(position, 1.0);
    out.worldNormal = normal;
    return out;
}

struct FsOut {
    @location(0) normalOut: vec4<f32>,
    @location(1) ormOut: vec4<f32>,
    @location(2) albedoOut: vec4<f32>,
}

@fragment
fn gbuf_fs(in: VsOut) -> FsOut {
    var out: FsOut;
    let n = normalize(in.worldNormal) * 0.5 + 0.5;
    out.normalOut = vec4<f32>(n, 1.0);
    out.ormOut = vec4<f32>(1.0, u.albedoRoughness.a, u.metallicPad.x, 1.0);
    out.albedoOut = vec4<f32>(u.albedoRoughness.rgb, 1.0);
    return out;
}
