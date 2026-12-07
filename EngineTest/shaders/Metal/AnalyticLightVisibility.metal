// Native Metal compute harness mirroring EngineTest/shaders/Vulkan/AnalyticLightVisibility.comp
// and AnalyticLightPhotometry.comp against Engine/Graphics/Metal/shaders/Lumen/WorldLightsCommon.metal.

#include <metal_stdlib>
using namespace metal;

#include "Lumen/WorldLightsCommon.metal"

struct Query {
    float4 positionBias;
    float4 normalReady;
    float4 lightDirectional;
};
static_assert(sizeof(Query) == 48, "Query ABI");

struct Receiver {
    float4 position;
    float4 normal;
};
static_assert(sizeof(Receiver) == 32, "Receiver ABI");

struct DispatchCounts {
    uint queryCount;
    uint _pad[3];
};

kernel void analyticLightVisibility(
    uint gid [[thread_position_in_grid]],
    device const Query*            queries           [[buffer(0)]],
    device int*                    results           [[buffer(1)]],
    device const GeometryNode*     geometryTop       [[buffer(2)]],
    device const GeometryNode*     geometryBottom    [[buffer(3)]],
    device const GeometryTriangle* geometryTriangles [[buffer(4)]],
    device const GeometryInstance* geometryInstances [[buffer(5)]],
    constant WorldLightMetalMeta&  metalMeta         [[buffer(6)]],
    constant DispatchCounts&       counts            [[buffer(7)]])
{
    if (gid >= counts.queryCount) return;
    WorldLightContext ctx{};
    ctx.geometryTop = geometryTop;
    ctx.geometryBottom = geometryBottom;
    ctx.geometryTriangles = geometryTriangles;
    ctx.geometryInstances = geometryInstances;
    ctx.meta = metalMeta;
    ctx.emitterEndpoint = uint2(0xffffffffu);

    Query q = queries[gid];
    bool ready = q.normalReady.w == 1.0f;
    if (q.lightDirectional.w == 1.0f) {
        results[gid] = wlAnalyticDirectionalVisibility(ctx, q.positionBias.xyz, q.normalReady.xyz,
                                                       q.lightDirectional.xyz, q.positionBias.w, ready);
    } else {
        results[gid] = wlAnalyticLocalVisibility(ctx, q.positionBias.xyz, q.normalReady.xyz,
                                                 q.lightDirectional.xyz, q.positionBias.w, ready);
    }
}

kernel void analyticLightPhotometry(
    uint gid [[thread_position_in_grid]],
    device const Receiver*         receivers         [[buffer(0)]],
    device float4*                 results           [[buffer(1)]],
    device const GeometryNode*     geometryTop       [[buffer(2)]],
    device const GeometryNode*     geometryBottom    [[buffer(3)]],
    device const GeometryTriangle* geometryTriangles [[buffer(4)]],
    device const GeometryInstance* geometryInstances [[buffer(5)]],
    device const WorldLightsBuffer* worldLights      [[buffer(6)]],
    constant WorldLightMetalMeta&  metalMeta         [[buffer(7)]],
    constant DispatchCounts&       counts            [[buffer(8)]])
{
    if (gid >= counts.queryCount) return;
    WorldLightContext ctx{};
    ctx.worldLights = worldLights;
    ctx.geometryTop = geometryTop;
    ctx.geometryBottom = geometryBottom;
    ctx.geometryTriangles = geometryTriangles;
    ctx.geometryInstances = geometryInstances;
    ctx.meta = metalMeta;
    ctx.hasShadowAtlas = false;
    ctx.hasSunBounds = false;
    ctx.emitterEndpoint = uint2(0xffffffffu);

    Receiver r = receivers[gid];
    float3 n = normalize(r.normal.xyz);
    float3 irradiance = float3(0.0f);
    depth2d<float> dummyDepth;
    texture2d<float> dummyTex;
    uint lightCount = wlLightCount(ctx);
    for (uint i = 0u; i < lightCount; ++i) {
        uint sampleCount = wlLightSampleCount(ctx, i);
        for (uint s = 0u; s < sampleCount; ++s) {
            float3 L, incoming;
            if (wlSampleCore(ctx, i, s, r.position.xyz, n, false,
                             dummyDepth, dummyTex, dummyTex, dummyTex, dummyTex, L, incoming)) {
                irradiance += incoming * max(dot(n, L), 0.0f);
            }
        }
    }
    results[gid] = float4(irradiance, float(lightCount));
}
