// SMAT v1 CardCapture fragment shader for D3D12 (HLSL 2021).
// Mirrors Engine/Graphics/Vulkan/shaders/Nanite/CardCapture.frag (-DPRIMAL_SURFACE_MATERIAL=1)
// and EngineTest/shaders/CardCapture.metal (card_capture_surface_fragment).

#include "../Common/TextureDimensions.hlsli"
#include "WorldSurfaceMaterial.hlsli"

struct MaterialInfo {
    uint   albedo_texture_idx;
    uint   orm_texture_idx;
    float3 albedo_tint;
    float  metallic_factor;
    float2 uv_scale;
    uint   flags;
};

cbuffer CardParams : register(b0, space0) {
    row_major float4x4 cb_view : packoffset(c0);
    row_major float4x4 cb_proj : packoffset(c4);
    float4 cb_center           : packoffset(c8);
    float4 cb_fwd              : packoffset(c9);
    float4 cb_misc             : packoffset(c10);
};

ByteAddressBuffer      mdb             : register(t9, space0);
Texture2DArray<float4> albedo_textures : register(t10, space0);
SamplerState           texture_sampler : register(s11, space0);
Texture2DArray<float4> orm_textures    : register(t12, space0);

struct StageInput {
    float2 VSOut_uv                    : TEXCOORD0;
    float3 VSOut_normal                : TEXCOORD1;
    nointerpolation uint VSOut_mat_id  : TEXCOORD2;
    float3 VSOut_world_pos             : TEXCOORD3;
};

struct StageOutput {
    float4 out_albedo     : SV_Target0;
    float4 out_normal     : SV_Target1;
    float  out_axis_depth : SV_Target2;
    float4 out_emission   : SV_Target3;
};

MaterialInfo load_material(uint idx) {
    uint base = idx * 12u;
    MaterialInfo m;
    m.albedo_texture_idx = mdb.Load((base + 0u) * 4u);
    m.orm_texture_idx    = mdb.Load((base + 2u) * 4u);
    m.albedo_tint = float3(
        asfloat(mdb.Load((base + 3u) * 4u)),
        asfloat(mdb.Load((base + 4u) * 4u)),
        asfloat(mdb.Load((base + 5u) * 4u)));
    m.metallic_factor = asfloat(mdb.Load((base + 6u) * 4u));
    m.uv_scale = float2(
        asfloat(mdb.Load((base + 9u) * 4u)),
        asfloat(mdb.Load((base + 10u) * 4u)));
    m.flags = mdb.Load((base + 11u) * 4u);
    return m;
}

uint encode_card_transport_alpha(uint flags) {
    uint transmission8 = (flags >> 8u) & 0xFFu;
    uint transmission4 = (transmission8 + 8u) / 17u;
    uint thickness8 = (flags >> 16u) & 0xFFu;
    uint thickness3 = (thickness8 + 18u) / 36u;
    return 0x80u | (transmission4 << 3u) | thickness3;
}

float2 octEncode(float3 n) {
    float l1 = abs(n.x) + abs(n.y) + abs(n.z);
    float2 r = n.xy / max(l1, 1e-12f);
    if (n.z < 0.0f) {
        r = (1.0f - abs(r.yx)) * lerp(float2(-1.0f, -1.0f), float2(1.0f, 1.0f), step(float2(0.0f, 0.0f), r.xy));
    }
    return r * 0.5f + 0.5f;
}

StageOutput main(StageInput input) {
    StageOutput output = (StageOutput)0;
    uint bytes = 0u;
    mdb.GetDimensions(bytes);
    uint words = bytes / 4u;
    if (input.VSOut_mat_id >= words / 12u) discard;
    MaterialInfo mat = load_material(input.VSOut_mat_id);
    if (any(isnan(mat.albedo_tint)) || any(isinf(mat.albedo_tint)) ||
        any(isnan(mat.uv_scale)) || any(isinf(mat.uv_scale)) ||
        any(mat.albedo_tint < float3(0.0f, 0.0f, 0.0f))) {
        discard;
    }
    float2 raw_uv = input.VSOut_uv * mat.uv_scale;
    float2 scaled_uv = frac(raw_uv);
    uint smatRec = smatRecord(mdb, input.VSOut_mat_id);
    if (!smatCovered(mdb, smatRec, raw_uv)) discard;

    int albedo_layers = int3(textureDimensions(albedo_textures, 0u)).z;
    float4 albedo_sample = float4(1.0f, 1.0f, 1.0f, 1.0f);
    if (mat.albedo_texture_idx != 0xffffffffu) {
        if (mat.albedo_texture_idx >= uint(albedo_layers)) discard;
        albedo_sample = albedo_textures.Sample(texture_sampler, float3(scaled_uv, float(mat.albedo_texture_idx)));
    }
    float3 base_color = albedo_sample.rgb * mat.albedo_tint;

    float metallic = clamp(mat.metallic_factor, 0.0f, 1.0f);
    if (cb_misc.w > 0.5f) {
        int orm_layers = int3(textureDimensions(orm_textures, 0u)).z;
        if (mat.orm_texture_idx != 0xffffffffu && mat.orm_texture_idx < uint(orm_layers)) {
            metallic = clamp(orm_textures.Sample(texture_sampler, float3(scaled_uv, float(mat.orm_texture_idx))).b, 0.0f, 1.0f);
        }
        base_color *= (1.0f - metallic);
    }

    float axis_depth = dot(input.VSOut_world_pos - cb_center.xyz, cb_fwd.xyz);
    if (any(isnan(base_color)) || any(isinf(base_color)) ||
        any(isnan(input.VSOut_normal)) || any(isinf(input.VSOut_normal)) ||
        dot(input.VSOut_normal, input.VSOut_normal) < 1e-8f ||
        isnan(axis_depth) || isinf(axis_depth) || axis_depth < 0.0f) {
        discard;
    }

    float3 N = normalize(input.VSOut_normal);
    bool frontFacing = dot(N, cb_fwd.xyz) <= 0.0f;
    if (!frontFacing) N = -N;

    output.out_albedo = float4(clamp(base_color, 0.0f, 1.0f), float(encode_card_transport_alpha(mat.flags)) / 255.0f);
    output.out_normal = float4(octEncode(N), 0.0f, 1.0f);
    output.out_axis_depth = axis_depth;
    output.out_emission = float4(smatEmission(mdb, smatRec, raw_uv, frontFacing), 1.0f);
    return output;
}
