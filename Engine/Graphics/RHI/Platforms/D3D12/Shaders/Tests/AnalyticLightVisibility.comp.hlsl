// D3D12 compute test harness mirroring EngineTest/shaders/Vulkan/AnalyticLightVisibility.comp
// and EngineTest/shaders/Metal/AnalyticLightVisibility.metal against WorldLightsCommon.hlsli.

#define WORLD_TABLE_REG       t6
#define WORLD_GEOM_TOP_REG    t2
#define WORLD_GEOM_BOTTOM_REG t3
#define WORLD_GEOM_TRIS_REG   t4
#define WORLD_GEOM_INST_REG   t5

#include "../Lumen/WorldLightsCommon.hlsli"

ByteAddressBuffer   queriesBuf : register(t0, space0);
RWByteAddressBuffer resultsBuf : register(u1, space0);

[numthreads(8, 1, 1)]
void analyticLightVisibility(uint3 dtid : SV_DispatchThreadID) {
    uint i = dtid.x;
    uint count = byteSize(queriesBuf) / 48u;
    if (i >= count) return;
    uint off = i * 48u;
    float4 positionBias     = asfloat(queriesBuf.Load4(off + 0u));
    float4 normalReady      = asfloat(queriesBuf.Load4(off + 16u));
    float4 lightDirectional = asfloat(queriesBuf.Load4(off + 32u));
    bool ready = normalReady.w == 1.0f;
    int vis = (lightDirectional.w == 1.0f)
        ? wlAnalyticDirectionalVisibility(positionBias.xyz, normalReady.xyz, lightDirectional.xyz, positionBias.w, ready)
        : wlAnalyticLocalVisibility(positionBias.xyz, normalReady.xyz, lightDirectional.xyz, positionBias.w, ready);
    resultsBuf.Store(i * 4u, asuint(vis));
}

[numthreads(8, 1, 1)]
void analyticLightPhotometry(uint3 dtid : SV_DispatchThreadID) {
    uint i = dtid.x;
    uint count = byteSize(queriesBuf) / 32u;
    if (i >= count) return;
    uint off = i * 32u;
    float4 pos = asfloat(queriesBuf.Load4(off + 0u));
    float4 nrm = asfloat(queriesBuf.Load4(off + 16u));
    float3 n = normalize(nrm.xyz);
    float3 irradiance = float3(0.0f, 0.0f, 0.0f);
    uint lightCount = wlAnalyticCount();
    for (uint li = 0u; li < lightCount; ++li) {
        uint sampleCount = wlLightSampleCount(li);
        for (uint s = 0u; s < sampleCount; ++s) {
            float3 L, incoming;
            if (wlSampleLight(li, s, pos.xyz, n, L, incoming)) {
                irradiance += incoming * max(dot(n, L), 0.0f);
            }
        }
    }
    resultsBuf.Store4(i * 16u, asuint(float4(irradiance, float(lightCount))));
}
