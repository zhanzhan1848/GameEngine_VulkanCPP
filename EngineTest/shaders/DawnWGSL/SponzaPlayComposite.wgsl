// WorldBounce returns irradiance from hit surfaces. Escaping rays contribute
// zero there. Supply the sky separately from the scene's convolved HDR cube.
struct View {
    view: mat4x4f,
    projection: mat4x4f,
    inverseVP: mat4x4f,
    eye: vec4f,
    jitter: vec4f,
    feet: vec4f,
}
@group(0) @binding(0) var<uniform> camera: View;
@group(0) @binding(1) var depth: texture_depth_2d;
@group(0) @binding(2) var normals: texture_2d<f32>;
@group(0) @binding(3) var orm: texture_2d<f32>;
@group(0) @binding(4) var baseColor: texture_2d<f32>;
@group(0) @binding(5) var direct: texture_2d<f32>;
@group(0) @binding(6) var bounce: texture_2d<f32>;
@group(0) @binding(7) var sky: texture_cube<f32>;
@group(0) @binding(8) var reflections: texture_2d<f32>;
@group(0) @binding(9) var visibility: texture_2d<f32>;
@group(0) @binding(10) var linearClamp: sampler;
@group(0) @binding(11) var hdr: texture_storage_2d<rgba16float, write>;

@compute @workgroup_size(8,8)
fn play_composite(@builtin(global_invocation_id) id: vec3u) {
    let size = textureDimensions(hdr);
    if (any(id.xy >= size)) { return; }
    let xy = vec2i(id.xy);
    let z = textureLoad(depth, xy, 0);
    var color = textureLoad(direct, xy, 0).rgb;
    if (z < 1.) {
        let uv = (vec2f(id.xy) + .5) / vec2f(size);
        let p = camera.inverseVP * vec4f(uv * vec2f(2,-2) + vec2f(-1,1), z, 1);
        let world = p.xyz / p.w;
        let n = normalize(textureLoad(normals, xy, 0).rgb * 2. - 1.);
        let material = textureLoad(orm, xy, 0).rgb;
        let base = textureLoad(baseColor, xy, 0).rgb;
        let irradiance = textureSampleLevel(bounce, linearClamp, uv, 0).rgb;
        let skyLight = textureSampleLevel(sky, linearClamp, n, 0).rgb;
        let skyVisibility = textureSampleLevel(visibility, linearClamp, uv, 0).r;
        // Occlusion of the diffuse surroundings by the player's lower capsule.
        let toBody = camera.feet.xyz + vec3f(0, .42, 0) - world;
        let contact = clamp(dot(normalize(toBody), n), 0., 1.) *
                      min(.88, .16 / max(dot(toBody, toBody), .01));
        let diffuse = base * (1. - material.b) * .96;
        let ambient = skyLight * 4.5 * material.r;
        color += diffuse * (irradiance * .318309886 + ambient) * (1. - contact);
        color += textureLoad(reflections, xy, 0).rgb * skyVisibility * .5;
    }
    textureStore(hdr, xy, vec4f(clamp(color, vec3f(0), vec3f(64)), 1));
}
