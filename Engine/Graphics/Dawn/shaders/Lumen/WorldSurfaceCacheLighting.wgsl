// WorldSurfaceCacheLighting.wgsl — Frozen V5 multi-light Surface Cache radiance
// producer for Dawn Native & Browser WebGPU.
// Total storage buffers = 8 (cards, dispatches, shadowPages in group 0 + 5 in group 1),
// strictly <= WebGPU 1.0 specification floor of 8.
// #include "Lumen/WorldLightsCommon.wgsl"

struct Card {
    center: vec4<f32>,
    extent: vec4<f32>,
    placement: vec4<u32>,
    owner: vec4<u32>,
}

struct Dispatch {
    range: vec4<u32>,
    address: vec4<u32>,
}

struct WorldSCParams {
    counts: vec4<u32>,     // x=texels, y=cards, z=atlasSize, w=useCSMForSun0
    policy: vec4<f32>,     // x=radiosityWeight, y=radiosityEnabled, z=csmBias, w=csmCascadeCount
    atlasMeta: vec4<u32>,  // x=shadowPageSide, y=shadowPageCols, z=0, w=0
    csmMatrices: array<mat4x4<f32>, 4>,
}

@group(0) @binding(0) var<storage, read> cards: array<Card>;
@group(0) @binding(1) var<storage, read> dispatches: array<Dispatch>;
@group(0) @binding(2) var<storage, read> shadowPages: array<WorldShadowPage>;
@group(0) @binding(3) var<uniform> params: WorldSCParams;
@group(0) @binding(4) var depthAtlas: texture_2d<f32>;
@group(0) @binding(5) var normalAtlas: texture_2d<f32>;
@group(0) @binding(6) var albedoAtlas: texture_2d<f32>;
@group(0) @binding(7) var emissiveAtlas: texture_2d<f32>;
@group(0) @binding(8) var indirectAtlas: texture_2d<f32>;
@group(0) @binding(9) var shadow0: texture_depth_2d;
@group(0) @binding(10) var shadow1: texture_depth_2d;
@group(0) @binding(11) var shadow2: texture_depth_2d;
@group(0) @binding(12) var shadow3: texture_depth_2d;
@group(0) @binding(13) var localShadowAtlas: texture_depth_2d;
@group(0) @binding(14) var lightingOut: texture_storage_2d<rgba16float, write>;
@group(0) @binding(15) var nodirectOut: texture_storage_2d<rgba16float, write>;

fn octDecode(uv: vec2<f32>) -> vec3<f32> {
    let f = uv * 2.0 - 1.0;
    var n = vec3<f32>(f, 1.0 - abs(f.x) - abs(f.y));
    if (n.z < 0.0) {
        n = vec3<f32>((1.0 - abs(n.yx)) * select(vec2<f32>(-1.0), vec2<f32>(1.0), n.xy >= vec2<f32>(0.0)), n.z);
    }
    return normalize(n);
}

fn cardWorld(pixel: vec2<u32>, depth: f32, c: Card) -> vec3<f32> {
    let uv = (vec2<f32>(pixel - c.placement.zw) + 0.5) / f32(c.placement.y & 65535u) - 0.5;
    let axis = c.placement.x & 255u;
    let sign = select(-1.0, 1.0, ((c.placement.x >> 8u) & 255u) != 0u);
    if (axis == 0u) { return c.center.xyz + vec3<f32>(sign * depth, uv.x * c.extent.y * 2.0, uv.y * c.extent.z * 2.0); }
    if (axis == 1u) { return c.center.xyz + vec3<f32>(uv.x * c.extent.x * 2.0, sign * depth, uv.y * c.extent.z * 2.0); }
    return c.center.xyz + vec3<f32>(uv.x * c.extent.x * 2.0, uv.y * c.extent.y * 2.0, sign * depth);
}

fn findCard(tid: u32, count: u32) -> u32 {
    var lo = 0u;
    var hi = count;
    while (lo < hi) {
        let mid = (lo + hi) >> 1u;
        let d = dispatches[mid];
        if (d.range.x + d.range.y <= tid) { lo = mid + 1u; } else { hi = mid; }
    }
    return lo;
}

fn atlasPixel(tid: u32, d: Dispatch) -> vec2<u32> {
    let local = tid - d.range.x;
    return vec2<u32>(d.range.w + local % d.range.z, d.address.x + local / d.range.z);
}

fn pcfDepth(map: texture_depth_2d, uv: vec2<f32>, z: f32) -> f32 {
    let dims = vec2<i32>(textureDimensions(map));
    let q = clamp(uv, vec2<f32>(0.0), vec2<f32>(1.0)) * vec2<f32>(dims) - 0.5;
    let base = vec2<i32>(floor(q));
    let a = max(base, vec2<i32>(0));
    let b = min(base + 1, dims - 1);
    var v = select(1.0, 0.0, z - 0.0015 > textureLoad(map, a, 0));
    v += select(1.0, 0.0, z - 0.0015 > textureLoad(map, vec2<i32>(b.x, a.y), 0));
    v += select(1.0, 0.0, z - 0.0015 > textureLoad(map, vec2<i32>(a.x, b.y), 0));
    v += select(1.0, 0.0, z - 0.0015 > textureLoad(map, b, 0));
    return v * 0.25;
}

fn csmVisibility(world: vec3<f32>, normal: vec3<f32>, footprint: f32) -> f32 {
    let p = world + normal * (footprint * params.policy.z);
    let cascades = min(u32(params.policy.w + 0.5), 4u);
    for (var c = 0u; c < cascades; c++) {
        let clip = params.csmMatrices[c] * vec4<f32>(p, 1.0);
        if (clip.w <= 1e-6) { continue; }
        let ndc = clip.xyz / clip.w;
        if (any(ndc.xy < vec2<f32>(-1.0)) || any(ndc.xy > vec2<f32>(1.0)) || ndc.z < 0.0 || ndc.z > 1.0) { continue; }
        let uv = vec2<f32>(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5);
        switch c {
            case 0u: { return pcfDepth(shadow0, uv, ndc.z); }
            case 1u: { return pcfDepth(shadow1, uv, ndc.z); }
            case 2u: { return pcfDepth(shadow2, uv, ndc.z); }
            default: { return pcfDepth(shadow3, uv, ndc.z); }
        }
    }
    return -1.0;
}

fn scAtlasBlocker(index: u32, light: WorldLightRecord, world: vec3<f32>, normal: vec3<f32>) -> i32 {
    let pageCount = min(wlShadowPageCount(), arrayLength(&shadowPages));
    if (pageCount == 0u || params.atlasMeta.x < 16u) { return -1; }
    let side = i32(params.atlasMeta.x);
    let cols = max(params.atlasMeta.y, 1u);
    let receiver = world + normalize(normal) * light.coneBias.y;
    for (var i = 0u; i < pageCount; i++) {
        let page = shadowPages[i];
        if (page.owner.x != index || page.owner.y != light.identity.x || page.owner.w != light.identity.y) {
            continue;
        }
        let clip = page.vp * vec4<f32>(receiver, 1.0);
        if (!(clip.w > 0.0)) { continue; }
        let ndc = clip.xyz / clip.w;
        let uv = ndc.xy * vec2<f32>(0.5, -0.5) + vec2<f32>(0.5);
        let margin = 2.0 / f32(side);
        if (ndc.z <= 0.0 || ndc.z >= 1.0 || any(uv < vec2<f32>(margin)) || any(uv >= vec2<f32>(1.0 - margin))) {
            continue;
        }
        let base = vec2<i32>(i32(i % cols), i32(i / cols)) * side + vec2<i32>(uv * f32(side));
        var hi = 0.0;
        for (var dy = -1; dy <= 1; dy++) {
            for (var dx = -1; dx <= 1; dx++) {
                hi = max(hi, textureLoad(localShadowAtlas, base + vec2<i32>(dx, dy), 0));
            }
        }
        if (ndc.z > hi + 1e-6) { return 0; }
        return -1;
    }
    return -1;
}

@compute @workgroup_size(256, 1, 1)
fn world_sc_light_eval(@builtin(global_invocation_id) id: vec3<u32>) {
    if (id.x >= params.counts.x) { return; }
    let index = findCard(id.x, params.counts.y);
    if (index >= params.counts.y) { return; }
    let d = dispatches[index];
    let c = cards[d.address.y];
    let pixel = atlasPixel(id.x, d);
    let at = vec2<i32>(pixel);
    let albedo = textureLoad(albedoAtlas, at, 0);
    let depth = textureLoad(depthAtlas, at, 0).r;
    let transport = u32(round(clamp(albedo.a, 0.0, 1.0) * 255.0));
    if ((transport & 128u) == 0u || !wlFinite1(depth) || depth < 0.0 || !wlFinite3(albedo.rgb) || !wlFinite1(albedo.a)) {
        textureStore(lightingOut, at, vec4<f32>(0.0));
        textureStore(nodirectOut, at, vec4<f32>(0.0));
        return;
    }
    let normal = octDecode(textureLoad(normalAtlas, at, 0).rg);
    let world = cardWorld(pixel, max(depth, 0.0), c);
    let emissive = min(textureLoad(emissiveAtlas, at, 0).rgb, vec3<f32>(8.0));
    let footprint = length(c.extent.xyz) / f32(max(c.placement.y & 65535u, 1u));

    var direct = vec3<f32>(0.0);
    var candidates = wlCandidates(world);
    let ready = worldLights.header.z == 1u;

    for (var ordinal = 0u; ordinal < candidates.count; ordinal++) {
        let li = wlCandidateIndex(&candidates, ordinal);
        let light = wlRecord(li);
        let ltype = light.identity.y;

        if (ltype == 0u && li == 0u && params.counts.w != 0u) {
            if (dot(light.directionOuter.xyz, light.directionOuter.xyz) < 1e-12 || light.colorIntensity.w <= 0.0) { continue; }
            let L = -normalize(light.directionOuter.xyz);
            let NdotL = max(dot(normal, L), 0.0);
            if (NdotL <= 0.0) { continue; }
            var vis = 1.0;
            if (light.identity.z != 0u) {
                let mapped = csmVisibility(world, normal, footprint);
                if (mapped >= 0.0) {
                    vis = mapped;
                } else {
                    vis = select(0.0, 1.0, wlAnalyticDirectionalVisibility(world, normal, L, light.coneBias.y, ready) == 1);
                }
            }
            direct += light.colorIntensity.rgb * (light.colorIntensity.w * NdotL * vis);
            continue;
        }

        if ((ltype == 1u || ltype == 2u) && light.identity.z != 0u && ready && wlShadowPageCount() > 0u) {
            if (scAtlasBlocker(li, light, world, normal) == 0) { continue; }
        }

        let sCount = wlLightSampleCount(li);
        for (var s = 0u; s < sCount; s++) {
            let sample = wlSampleLightBVH(li, s, world, normal);
            if (sample.valid) {
                direct += sample.incoming * max(dot(normal, sample.L), 0.0);
            }
        }
    }

    var tile = vec3<f32>(0.0);
    if (params.policy.y > 0.5) {
        let samp = textureLoad(indirectAtlas, at, 0);
        if (samp.a > 0.0) { tile = samp.rgb * params.policy.x; }
    }
    let result = min(direct * albedo.rgb / WL_PI + tile + emissive, vec3<f32>(64.0));
    textureStore(lightingOut, at, vec4<f32>(result, 1.0));
    textureStore(nodirectOut, at, vec4<f32>(clamp(result - direct * albedo.rgb / WL_PI, vec3<f32>(0.0), vec3<f32>(64.0)), 1.0));
}

@compute @workgroup_size(8, 8, 1)
fn world_sc_clear(@builtin(global_invocation_id) id: vec3<u32>) {
    let size = textureDimensions(lightingOut);
    if (any(id.xy >= size)) { return; }
    textureStore(lightingOut, vec2<i32>(id.xy), vec4<f32>(0.0));
    textureStore(nodirectOut, vec2<i32>(id.xy), vec4<f32>(0.0));
}
