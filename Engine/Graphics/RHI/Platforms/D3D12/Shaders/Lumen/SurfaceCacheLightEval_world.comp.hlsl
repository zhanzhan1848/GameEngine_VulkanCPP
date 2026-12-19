// Frozen V5 multi-light SurfaceCacheLightEval compute shader for D3D12 (HLSL 2021).
// Compiled into Lumen/SurfaceCacheLightEval_world.comp.cso and (with -DPRIMAL_WORLD_SHADOW_ATLAS=1)
// Lumen/SurfaceCacheLightEval_world_atlas.comp.cso.

#define WORLD_TABLE_REG         t17
#define WORLD_GEOM_TOP_REG      t18
#define WORLD_GEOM_BOTTOM_REG   t19
#define WORLD_GEOM_TRIS_REG     t20
#define WORLD_GEOM_INST_REG     t21
#define WORLD_SURFACE_TABLE_REG t31
#define WORLD_SURFACE_GEOM_REG  t32
#define WORLD_GRID_REG          t33

#ifdef PRIMAL_WORLD_SHADOW_ATLAS
#define WORLD_ATLAS_VIEWS_REG   t22
#define WORLD_ATLAS_DEPTH_REG   t23
#define WORLD_CSM_REG           t24
#define WORLD_SUN_DEPTH0_REG    t25
#define WORLD_SUN_DEPTH1_REG    t26
#define WORLD_SUN_DEPTH2_REG    t27
#define WORLD_SUN_DEPTH3_REG    t28
#endif

#include "WorldLightsCommon.hlsli"
#include "WorldLightAudit.hlsli"

struct SurfaceCacheCard {
    float4 center;
    float4 extent;
    uint   axis_direction;
    uint   resolution;
    uint   atlas_offset_x;
    uint   atlas_offset_y;
    uint   mesh_instance_id;
    uint   static_mesh_slot;
    uint   flags;
    uint   page_card;
};

struct SurfaceCacheParams {
    uint  atlas_size;
    uint  page_size;
    uint  capture_budget_pages;
    uint  max_cards;
    float update_distance;
    float importance_weight;
    uint  max_lights_per_tile;
    uint  indirect_rays_per_probe;
    float indirect_temporal_weight;
    float indirect_near_distance;
    uint  lookup_count;
    uint  _pad;
};

struct FlattenedLightingParams {
    SurfaceCacheParams sc_params;
    uint   total_texels;
    uint   card_count;
    uint   light_count;
    uint   opensky_v2;
    float4 ddgi_origin_spacing;
    uint4  ddgi_counts_valid;
    uint4  radiosity_gate;
    float  probe_feed_bootstrap;
    uint   radiosity_solo;
    uint   page_table_enabled;
};

struct CardDispatchInfo {
    uint texel_offset;
    uint texel_count;
    uint resolution;
    uint atlas_offset_x;
    uint atlas_offset_y;
    uint card_index;
    uint _pad1;
    uint _pad2;
};

RWTexture2D<unorm float4> albedo_atlas        : register(u0, space0);
RWTexture2D<float2>       normal_atlas        : register(u1, space0);
RWTexture2D<float4>       emissive_atlas      : register(u2, space0);
RWTexture2D<float4>       lighting_out        : register(u3, space0);

cbuffer FlattenedLightingParamsBlock : register(b4, space0) {
    FlattenedLightingParams flp_params : packoffset(c0);
};

ByteAddressBuffer         cards               : register(t5, space0);
ByteAddressBuffer         lights              : register(t6, space0);
ByteAddressBuffer         card_dispatch       : register(t7, space0);
RWTexture2D<float4>       prev_lighting_atlas : register(u8, space0);
ByteAddressBuffer         shadow_vis          : register(t9, space0);
ByteAddressBuffer         ddgiIrr             : register(t10, space0);
RWTexture2D<float>        depth_atlas         : register(u11, space0);
RWTexture2D<float4>       indirect_out        : register(u12, space0);
ByteAddressBuffer         ddgiDepth           : register(t13, space0);
ByteAddressBuffer         ddgiOpenSky         : register(t14, space0);
ByteAddressBuffer         pageTable           : register(t15, space0);
RWTexture2D<float4>       nodirect_out        : register(u16, space0);

TextureCube<float4>       diffuseSky          : register(t29, space0);
SamplerState              skySampler          : register(s30, space0);

SurfaceCacheCard loadCard(uint idx) {
    uint off = idx * 64u;
    SurfaceCacheCard c;
    c.center = asfloat(cards.Load4(off + 0u));
    c.extent = asfloat(cards.Load4(off + 16u));
    uint4 m0 = cards.Load4(off + 32u);
    uint4 m1 = cards.Load4(off + 48u);
    c.axis_direction   = m0.x;
    c.resolution       = m0.y;
    c.atlas_offset_x   = m0.z;
    c.atlas_offset_y   = m0.w;
    c.mesh_instance_id = m1.x;
    c.static_mesh_slot = m1.y;
    c.flags            = m1.z;
    c.page_card        = m1.w;
    return c;
}

CardDispatchInfo loadDispatch(uint idx) {
    uint off = idx * 32u;
    uint4 a = card_dispatch.Load4(off);
    uint4 b = card_dispatch.Load4(off + 16u);
    CardDispatchInfo d;
    d.texel_offset   = a.x;
    d.texel_count    = a.y;
    d.resolution     = a.z;
    d.atlas_offset_x = a.w;
    d.atlas_offset_y = b.x;
    d.card_index     = b.y;
    d._pad1          = b.z;
    d._pad2          = b.w;
    return d;
}

float3 octDecode(float2 f) {
    f = f * 2.0f - 1.0f;
    float3 n = float3(f.x, f.y, 1.0f - abs(f.x) - abs(f.y));
    float t = clamp(-n.z, 0.0f, 1.0f);
    n.xy += lerp(float2(t, t), float2(-t, -t), step(float2(0.0f, 0.0f), n.xy));
    return normalize(n);
}

float3 cardTexelToWorld(uint2 atlas_uv, float depth, SurfaceCacheCard card) {
    float u = (float(atlas_uv.x - card.atlas_offset_x) + 0.5f) / float(card.resolution);
    float v = (float(atlas_uv.y - card.atlas_offset_y) + 0.5f) / float(card.resolution);
    uint axis = card.axis_direction & 0xFFu;
    uint dir  = (card.axis_direction >> 8u) & 0xFFu;
    float3 lp;
    if (axis == 0u) {
        lp.x = (dir > 0u ? 1.0f : -1.0f) * depth;
        lp.y = (u - 0.5f) * card.extent.y * 2.0f;
        lp.z = (v - 0.5f) * card.extent.z * 2.0f;
    } else if (axis == 1u) {
        lp.y = (dir > 0u ? 1.0f : -1.0f) * depth;
        lp.x = (u - 0.5f) * card.extent.x * 2.0f;
        lp.z = (v - 0.5f) * card.extent.z * 2.0f;
    } else {
        lp.z = (dir > 0u ? 1.0f : -1.0f) * depth;
        lp.x = (u - 0.5f) * card.extent.x * 2.0f;
        lp.y = (v - 0.5f) * card.extent.y * 2.0f;
    }
    return lp + card.center.xyz;
}

float3 evalProbeIrradianceSH9(float3 sh[9], float3 n) {
    float x = n.x, y = n.y, z = n.z;
    return sh[0] * 0.28209478f
         + sh[1] * (-0.32573503f * y)
         + sh[2] * ( 0.32573503f * z)
         + sh[3] * (-0.32573503f * x)
         + sh[4] * ( 0.27313712f * x * y)
         + sh[5] * (-0.27313712f * y * z)
         + sh[6] * ( 0.07884789f * (3.0f * z * z - 1.0f))
         + sh[7] * (-0.27313712f * z * x)
         + sh[8] * ( 0.13656855f * (x * x - y * y));
}

float3 gatherProbeSH(uint pidx, float3 N) {
    float3 sh[9];
    for (int i = 0; i < 9; ++i) {
        sh[i] = asfloat(ddgiIrr.Load4((pidx * 9u + uint(i)) * 16u)).xyz;
    }
    return max(evalProbeIrradianceSH9(sh, N), float3(0.0f, 0.0f, 0.0f));
}

float2 scGatherOctEncode(float3 d) {
    float l1 = abs(d.x) + abs(d.y) + abs(d.z);
    float2 u = d.xy / l1;
    float2 s = float2(u.x >= 0.0f ? 1.0f : -1.0f, u.y >= 0.0f ? 1.0f : -1.0f);
    if (d.z < 0.0f) u = (1.0f - abs(u.yx)) * s;
    return u * 0.5f + 0.5f;
}

float2 scSampleProbeDepthMV(uint probeIdx, float3 dirToSurface) {
    float2 uv = scGatherOctEncode(dirToSurface);
    uint2 texel = uint2(clamp(uint(uv.x * 8.0f), 0u, 7u), clamp(uint(uv.y * 8.0f), 0u, 7u));
    uint octIdx = texel.y * 8u + texel.x;
    uint base = probeIdx * 128u;
    return float2(asfloat(ddgiDepth.Load((base + octIdx) * 4u)),
                  asfloat(ddgiDepth.Load((base + 64u + octIdx) * 4u)));
}

float scVisibilityWeight(float distToProbe, float mean, float variance) {
    float dist = max(distToProbe - mean, 0.0f);
    if (variance < 0.0001f) return 1.0f;
    float cheb = variance / (variance + dist * dist);
    return clamp(max(cheb * 2.0f, 0.2f), 0.0f, 1.0f);
}

float3 gatherProbeIrradiance(float3 worldPos, float3 N, out bool inVolume) {
    inVolume = false;
    if (flp_params.ddgi_counts_valid.w == 0u) return float3(0.0f, 0.0f, 0.0f);
    float3 org = flp_params.ddgi_origin_spacing.xyz;
    float spacing = max(flp_params.ddgi_origin_spacing.w, 0.01f);
    int3 counts = int3(flp_params.ddgi_counts_valid.xyz);
    float3 gp = (worldPos - org) / spacing;
    float3 gridMax = float3(counts - int3(1, 1, 1));
    if (any(gp < float3(0.0f, 0.0f, 0.0f)) || any(gp > gridMax)) return float3(0.0f, 0.0f, 0.0f);
    inVolume = true;
    int3 b0 = clamp(int3(floor(gp)), int3(0, 0, 0), counts - int3(1, 1, 1));
    int3 b1 = min(b0 + int3(1, 1, 1), counts - int3(1, 1, 1));
    float3 fr = clamp(frac(gp), float3(0.0f, 0.0f, 0.0f), float3(1.0f, 1.0f, 1.0f));
    float pixOpen = 0.0f, pixOpenW = 0.0f;
    if (flp_params.radiosity_gate.w != 0u) {
        for (int z = 0; z < 2; ++z)
            for (int y = 0; y < 2; ++y)
                for (int x = 0; x < 2; ++x) {
                    float tw = lerp(1.0f - fr.x, fr.x, float(x)) *
                               lerp(1.0f - fr.y, fr.y, float(y)) *
                               lerp(1.0f - fr.z, fr.z, float(z));
                    if (tw <= 0.0f) continue;
                    int3 pc = int3(x ? b1.x : b0.x, y ? b1.y : b0.y, z ? b1.z : b0.z);
                    uint pidx = uint(pc.x) + uint(counts.x) * (uint(pc.y) + uint(counts.y) * uint(pc.z));
                    pixOpen += asfloat(ddgiOpenSky.Load((pidx * 2u) * 4u)) * tw;
                    pixOpenW += tw;
                }
        if (pixOpenW > 0.0f) pixOpen /= pixOpenW;
    }
    float3 accVis = float3(0.0f, 0.0f, 0.0f), accLow = float3(0.0f, 0.0f, 0.0f);
    float visW = 0.0f, lowW = 0.0f;
    for (int z = 0; z < 2; ++z) {
        for (int y = 0; y < 2; ++y) {
            for (int x = 0; x < 2; ++x) {
                float tw = lerp(1.0f - fr.x, fr.x, float(x)) *
                           lerp(1.0f - fr.y, fr.y, float(y)) *
                           lerp(1.0f - fr.z, fr.z, float(z));
                if (tw <= 0.0f) continue;
                int3 pc = int3(x ? b1.x : b0.x, y ? b1.y : b0.y, z ? b1.z : b0.z);
                uint pidx = uint(pc.x) + uint(counts.x) * (uint(pc.y) + uint(counts.y) * uint(pc.z));
                float3 probePos = org + float3(pc) * spacing;
                float3 toSurf = worldPos - probePos;
                float dist = length(toSurf);
                float3 dirToSurf = (dist > 1e-4f) ? (toSurf / dist) : float3(0.0f, 1.0f, 0.0f);
                float backface = clamp((dot(-dirToSurf, N) + 1.0f) * 0.5f, 0.0f, 1.0f);
                backface = backface * backface + 0.05f;
                float2 mv = scSampleProbeDepthMV(pidx, dirToSurf);
                float vis = scVisibilityWeight(dist, mv.x, mv.y);
                float openW = 1.0f;
                if (flp_params.radiosity_gate.w != 0u) {
                    float pOpen = asfloat(ddgiOpenSky.Load((pidx * 2u) * 4u));
                    if (pixOpen < 0.35f && pOpen > 0.5f) openW = 0.05f;
                }
                float w = tw * backface * vis * openW;
                float3 shIrr = gatherProbeSH(pidx, N);
                if (vis > 0.3f) { accVis += shIrr * w; visW += w; }
                else { accLow += shIrr * w; lowW += w; }
            }
        }
    }
    if (visW > 1e-5f) return accVis / visW;
    if (lowW > 1e-5f) return accLow / lowW;
    return float3(0.0f, 0.0f, 0.0f);
}

[numthreads(256, 1, 1)]
void main(uint3 dispatchThreadID : SV_DispatchThreadID) {
    uint gid = dispatchThreadID.x;
    if (gid >= flp_params.total_texels) return;

    uint lo = 0u, hi = flp_params.card_count;
    while (lo < hi) {
        uint mid = (lo + hi) >> 1u;
        CardDispatchInfo info = loadDispatch(mid);
        if (gid < info.texel_offset) hi = mid;
        else if (gid >= info.texel_offset + info.texel_count) lo = mid + 1u;
        else { lo = mid; break; }
    }
    if (lo >= flp_params.card_count) return;
    CardDispatchInfo disp = loadDispatch(lo);
    uint localIdx = gid - disp.texel_offset;
    uint res = max(disp.resolution, 1u);
    uint lx = localIdx % res;
    uint ly = localIdx / res;
    uint2 atlasUV = uint2(disp.atlas_offset_x + lx, disp.atlas_offset_y + ly);

    float4 alb = albedo_atlas[atlasUV];
    if (alb.a < 0.01f) {
        lighting_out[atlasUV] = float4(0.0f, 0.0f, 0.0f, 0.0f);
        nodirect_out[atlasUV] = float4(0.0f, 0.0f, 0.0f, 0.0f);
        return;
    }

    float depth = depth_atlas[atlasUV];
    if (depth < 0.0f || isnan(depth) || isinf(depth)) {
        lighting_out[atlasUV] = float4(0.0f, 0.0f, 0.0f, 0.0f);
        nodirect_out[atlasUV] = float4(0.0f, 0.0f, 0.0f, 0.0f);
        return;
    }

    SurfaceCacheCard card = loadCard(disp.card_index);
    float3 worldPos = cardTexelToWorld(atlasUV, depth, card);
    float3 N = octDecode(normal_atlas[atlasUV]);
    float3 diffuseRho = alb.rgb;

    float3 directE = float3(0.0f, 0.0f, 0.0f);
    WorldLightCandidates candidates = wlLightCandidates(worldPos);
#ifdef PRIMAL_P4_LIGHT_AUDIT
    // Probe the cards actually dispatched this frame and retain stable card IDs.
    uint2 texel = uint2(lx, ly);
    uint probe = all(texel == res / 2u) ? 2u * lo : all(texel == res / 4u) ? 2u * lo + 1u : 16u;
    uint audit = wlAuditQuery(candidates, worldPos, atlasUV, disp.card_index, probe);
#endif
    for (uint ordinal = 0u; ordinal < candidates.count; ++ordinal) {
        uint i = wlCandidateIndex(candidates, ordinal);
#ifdef PRIMAL_P4_LIGHT_AUDIT
        bool shaded = false;
#endif
        uint sampleCount = wlLightSampleCount(i);
        for (uint s = 0u; s < sampleCount; ++s) {
            float3 L, incoming;
            if (!wlSampleLight(i, s, worldPos, N, L, incoming)) continue;
#ifdef PRIMAL_P4_LIGHT_AUDIT
            shaded = true;
#endif
            directE += incoming * max(dot(N, L), 0.0f);
        }
#ifdef PRIMAL_P4_LIGHT_AUDIT
        wlAuditCandidate(audit, ordinal, i, shaded);
#endif
    }
#ifdef PRIMAL_P4_LIGHT_AUDIT
    wlAuditLinear(audit, directE);
#endif
    float3 skyE = wlSkyIrradiance(diffuseSky, skySampler, worldPos, N);
    float3 directRadiance = (diffuseRho / WL_PI) * (directE + skyE);
    float3 emissive = max(emissive_atlas[atlasUV].rgb, float3(0.0f, 0.0f, 0.0f));

    float3 indirectRad = float3(0.0f, 0.0f, 0.0f);
    if (flp_params.radiosity_gate.x != 0u) {
        bool inVol = false;
        float3 probeIrr = gatherProbeIrradiance(worldPos, N, inVol);
        float3 radIrr = indirect_out[atlasUV].rgb;
        float3 combIrr = (flp_params.radiosity_solo != 0u) ? radIrr : (inVol ? probeIrr : radIrr);
        indirectRad = (diffuseRho / WL_PI) * max(combIrr, float3(0.0f, 0.0f, 0.0f));
    }

    lighting_out[atlasUV] = float4(directRadiance + emissive + indirectRad, 1.0f);
    nodirect_out[atlasUV] = float4(emissive + indirectRad, 1.0f);
}
