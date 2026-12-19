// Separable Gaussian in linear HDR. Include the sharp source once in the
// vertical pass. ToneMapping adds this texture before exposure and ACES.
@group(0) @binding(0) var emission: texture_2d<f32>;
@group(0) @binding(1) var source: texture_2d<f32>;
@group(0) @binding(2) var linearClamp: sampler;
@group(0) @binding(3) var output: texture_storage_2d<rgba16float, write>;

fn blur(uv: vec2f, stepUV: vec2f) -> vec3f {
    var sum = textureSampleLevel(source, linearClamp, uv, 0).rgb * .227027;
    for (var i = 1; i <= 4; i++) {
        let offset = f32(i) * stepUV;
        let weight = array<f32, 4>(.1945946, .1216216, .054054, .016216)[i-1];
        sum += (textureSampleLevel(source, linearClamp, uv + offset, 0).rgb +
                textureSampleLevel(source, linearClamp, uv - offset, 0).rgb) * weight;
    }
    return sum;
}

@compute @workgroup_size(8,8)
fn horizontal(@builtin(global_invocation_id) id: vec3u) {
    let size = textureDimensions(output);
    if (any(id.xy >= size)) { return; }
    let uv = (vec2f(id.xy) + .5) / vec2f(size);
    textureStore(output, id.xy, vec4f(blur(uv, vec2f(1.5, 0) / vec2f(size)), 1));
}

@compute @workgroup_size(8,8)
fn vertical(@builtin(global_invocation_id) id: vec3u) {
    let size = textureDimensions(output);
    if (any(id.xy >= size)) { return; }
    let uv = (vec2f(id.xy) + .5) / vec2f(size);
    let sharp = textureLoad(emission, id.xy, 0).rgb;
    let halo = blur(uv, vec2f(0, 3) / vec2f(size));
    textureStore(output, id.xy, vec4f(sharp + .48 * halo, 1));
}
