// Bindings match the scene renderer. Padded vectors mirror the C++ light ABI
// (16-byte math::v3 with its following scalar in the next lane).
struct View { vp: mat4x4f, inverseVP: mat4x4f, previousVP: mat4x4f };
struct Scene {
    prefix: array<vec4f, 15>, camera: vec4f, shadowVP: array<mat4x4f, 4>,
    shadowParams: vec4f, ambient: vec4f
};
struct Directional {
    cascades: array<mat4x4f, 4>, splits: vec4f, directionEnergy: vec4f, color: vec4f
};
struct Punctual {
    position: vec4f, energy: vec4f, direction: vec4f, range: vec4f,
    color: vec4f, outerCone: vec4f, attenuation: vec4f,
    innerCone: f32, kind: i32, shadowIndex: i32, photometric: f32, shadowVP: mat4x4f
};
struct Lights { counts: vec4u, suns: array<Directional, 4>, lamps: array<Punctual, 128> };

@group(0) @binding(0) var<uniform> view: View;
@group(0) @binding(1) var<uniform> scene: Scene;
@group(0) @binding(2) var albedo: texture_2d<f32>;
@group(0) @binding(3) var normal: texture_2d<f32>;
@group(0) @binding(4) var orm: texture_2d<f32>;
@group(0) @binding(5) var depth: texture_depth_2d;
@group(0) @binding(6) var shadowMap: texture_depth_2d;
@group(0) @binding(8) var irradianceMap: texture_cube<f32>;
@group(0) @binding(9) var prefilterMap: texture_cube<f32>;
@group(0) @binding(10) var brdfLUT: texture_2d<f32>;
@group(0) @binding(11) var defaultSampler: sampler;
@group(0) @binding(12) var brdfSampler: sampler;
@group(0) @binding(13) var<uniform> lights: Lights;

fn visibility(world: vec3f) -> f32 {
    let clip = scene.shadowVP[0] * vec4f(world, 1.0);
    let ndc = clip.xyz / clip.w;
    let uv = vec2f(ndc.x, ndc.y * scene.shadowParams.w) * 0.5 + 0.5;
    if (any(uv < vec2f(0.0)) || any(uv >= vec2f(1.0)) || ndc.z < 0.0 || ndc.z > 1.0) { return 1.0; }
    let size = vec2i(textureDimensions(shadowMap));
    let center = vec2i(uv * vec2f(size));
    var sum = 0.0;
    for (var y = -1; y <= 1; y++) {
        for (var x = -1; x <= 1; x++) {
            let tap = clamp(center + vec2i(x,y), vec2i(0), size - 1);
            let d = textureLoad(shadowMap, tap, 0);
            sum += select(0.0, 1.0, ndc.z - 0.006 <= d);
        }
    }
    return sum / 9.0;
}

fn direct(n: vec3f, v: vec3f, l: vec3f, base: vec3f, rough: f32, metal: f32) -> vec3f {
    let nl = saturate(dot(n,l));
    let nv = max(dot(n,v), 0.001);
    let h = normalize(l + v);
    let a2 = max(pow(rough,4.0), 0.0001);
    let nh = saturate(dot(n,h));
    let f0 = mix(vec3f(0.04), base, metal);
    let f = f0 + (1.0-f0) * pow(1.0-saturate(dot(v,h)),5.0);
    let den = nh*nh*(a2-1.0)+1.0;
    let k = (rough+1.0)*(rough+1.0)/8.0;
    let spec = a2 / max(4.0*den*den*(nv*(1.0-k)+k)*(nl*(1.0-k)+k), 0.00001);
    return nl / 3.14159265 * ((1.0-f)*(1.0-metal)*base + f*spec);
}

@fragment fn DeferredMultiLight(@builtin(position) pos: vec4f) -> @location(0) vec4f {
    let p = vec2i(pos.xy);
    let z = textureLoad(depth, p, 0);
    if (z >= 1.0) { return vec4f(0.0, 0.0, 0.0, 1.0); }
    let uv = pos.xy / vec2f(textureDimensions(depth));
    let xy = (uv * 2.0 - 1.0) * vec2f(1.0, scene.shadowParams.w);
    let h = view.inverseVP * vec4f(xy,z,1.0);
    let world = h.xyz / h.w;
    let v = normalize(scene.camera.xyz - world);
    let normalSample = textureLoad(normal,p,0);
    let n = normalize(normalSample.xyz * 2.0 - 1.0);
    let base = textureLoad(albedo,p,0).rgb;
    let material = textureLoad(orm,p,0).rgb;
    let rough = max(material.g,0.045);
    var color = base * scene.ambient.rgb * scene.ambient.a * material.r;
    if (lights.counts.z != 0u) {
        let nv = saturate(dot(n,v));
        let f0 = mix(vec3f(0.04), base, material.b);
        let f = f0 + (max(vec3f(1.0-rough), f0) - f0) * pow(1.0-nv, 5.0);
        let kd = (1.0-f) * (1.0-material.b);
        let diffuse = textureSampleLevel(irradianceMap, defaultSampler, n, 0.0).rgb;
        let mip = rough * f32(textureNumLevels(prefilterMap) - 1u);
        let reflected = textureSampleLevel(prefilterMap, defaultSampler, reflect(-v,n), mip).rgb;
        let brdf = textureSampleLevel(brdfLUT, brdfSampler, vec2f(nv,rough), 0.0).rg;
        color += (kd * base * diffuse + reflected * (f * brdf.x + brdf.y)) * material.r;
    }
    for (var i = 0u; i < min(4u,lights.counts.x); i++) {
        let sun = lights.suns[i];
        var vis = 1.0;
        if (i == 0u) { vis = visibility(world); }
        color += direct(n,v,-normalize(sun.directionEnergy.xyz),base,rough,material.b)
               * sun.color.rgb * sun.directionEnergy.w * vis;
    }
    for (var i = 0u; i < min(128u,lights.counts.y); i++) {
        let lamp = lights.lamps[i];
        let delta = lamp.position.xyz-world;
        let distance = length(delta);
        let l = delta / max(distance,0.0001);
        let cosine = dot(lamp.direction.xyz,-l);
        var att: f32;
        if (lamp.photometric > 0.5) {
            if (distance <= 1e-6 || (lamp.range.x > 0.0 && distance >= lamp.range.x)) { continue; }
            att = 1.0 / max(distance * distance, 0.0001);
            if (lamp.range.x > 0.0) {
                att *= 1.0 - smoothstep(0.8, 1.0, distance / lamp.range.x);
            }
            if (lamp.kind == 2) {
                if (lamp.innerCone == lamp.outerCone.x) {
                    att *= step(lamp.innerCone, cosine);
                } else {
                    att *= smoothstep(lamp.outerCone.x, lamp.innerCone, cosine);
                }
            }
        } else {
            att = saturate(1.0 - distance / max(lamp.range.x,0.0001));
            att *= att;
            if (lamp.kind == 2) {
                att *= saturate((cosine-lamp.outerCone.x) / max(lamp.innerCone-lamp.outerCone.x,0.00001));
            }
        }
        if (att > 0.0) {
            color += direct(n,v,l,base,rough,material.b) * lamp.color.rgb * lamp.energy.x * att;
        }
    }
    return vec4f(color + base * (3.0 * saturate(1.0 - normalSample.a)),1.0);
}
