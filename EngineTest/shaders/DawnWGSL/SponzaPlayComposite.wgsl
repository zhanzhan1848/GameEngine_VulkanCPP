// SPGI has already sampled the standard solar direct buffer. Add only the
// player's local lights here, leaving DDGI, SPGI and IBL to the shared Fusion.
@group(0) @binding(0) var orm: texture_2d<f32>;
@group(0) @binding(1) var baseColor: texture_2d<f32>;
@group(0) @binding(2) var sunlight: texture_2d<f32>;
@group(0) @binding(3) var localDirect: texture_2d<f32>;
@group(0) @binding(4) var localBounce: texture_2d<f32>;
@group(0) @binding(5) var linearClamp: sampler;
@group(0) @binding(6) var combined: texture_storage_2d<rgba16float, write>;

@compute @workgroup_size(8,8)
fn play_composite(@builtin(global_invocation_id) id: vec3u) {
    let size = textureDimensions(combined);
    if (any(id.xy >= size)) { return; }
    let xy = vec2i(id.xy);
    let uv = (vec2f(id.xy) + .5) / vec2f(size);
    let direct = textureLoad(sunlight, xy, 0).rgb + textureLoad(localDirect, xy, 0).rgb;
    let irradiance = textureSampleLevel(localBounce, linearClamp, uv, 0).rgb;
    let diffuse = textureLoad(baseColor, xy, 0).rgb * (1. - textureLoad(orm, xy, 0).b) * .96;
    textureStore(combined, xy, vec4f(direct + irradiance * diffuse * .318309886, 1));
}
