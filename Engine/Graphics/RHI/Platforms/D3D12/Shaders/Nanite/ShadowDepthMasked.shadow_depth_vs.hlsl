// SMAT v1 masked shadow depth vertex shader for D3D12 (HLSL 2021).
// Mirrors Nanite/ShadowDepth.hlsl + elements UV / material_id pass-through.

struct ShadowDepthUniforms {
    row_major float4x4 light_view_projection;
    uint4 counts;
};

cbuffer uniforms : register(b0, space0) {
    ShadowDepthUniforms u : packoffset(c0);
};

ByteAddressBuffer visible_clusters         : register(t1, space0);
ByteAddressBuffer cluster_map              : register(t2, space0);
ByteAddressBuffer instances                : register(t3, space0);
ByteAddressBuffer meshlets                 : register(t4, space0);
ByteAddressBuffer meshlet_vertex_indices   : register(t5, space0);
ByteAddressBuffer meshlet_triangle_indices : register(t6, space0);
ByteAddressBuffer vertex_positions         : register(t7, space0);
ByteAddressBuffer elements                 : register(t8, space0);

struct StageInput {
    uint vertexID   : SV_VertexID;
    uint instanceID : SV_InstanceID;
};

struct StageOutput {
    float4 positionCS               : SV_Position;
    float2 uv                       : TEXCOORD0;
    nointerpolation uint materialId : TEXCOORD1;
};

StageOutput main(StageInput input) {
    StageOutput output = (StageOutput)0;
    uint triIdx = input.vertexID / 3u;
    uint clusterIdx = visible_clusters.Load(input.instanceID * 4u);
    uint4 cmap = cluster_map.Load4(clusterIdx * 16u);
    uint4 mHeader = meshlets.Load4(cmap.x * 64u);
    if (triIdx >= mHeader.w) {
        output.positionCS = float4(0.0f, 0.0f, 2.0f, 1.0f);
        output.positionCS.y = -output.positionCS.y;
        return output;
    }
    uint instOff = cmap.y * 192u;
    row_major float4x4 worldMatrix = asfloat(uint4x4(
        instances.Load4(instOff + 0u),
        instances.Load4(instOff + 16u),
        instances.Load4(instOff + 32u),
        instances.Load4(instOff + 48u)));
    uint byteIdx = mHeader.y + triIdx * 3u + (input.vertexID % 3u);
    uint localV = (meshlet_triangle_indices.Load((byteIdx / 4u) * 4u) >> ((byteIdx % 4u) * 8u)) & 255u;
    uint globalV = meshlet_vertex_indices.Load((mHeader.x + localV) * 4u);
    float3 pos = float3(
        asfloat(vertex_positions.Load((globalV * 3u + 0u) * 4u)),
        asfloat(vertex_positions.Load((globalV * 3u + 1u) * 4u)),
        asfloat(vertex_positions.Load((globalV * 3u + 2u) * 4u)));
    float4 clip = mul(mul(float4(pos, 1.0f), worldMatrix), u.light_view_projection);
    clip.z += 0.001f;
    output.positionCS = clip;
    output.positionCS.y = -output.positionCS.y;
    uint elemOff = (globalV * 6u + 4u) * 4u;
    output.uv = float2(asfloat(elements.Load(elemOff)), 1.0f - asfloat(elements.Load(elemOff + 4u)));
    output.materialId = cmap.z;
    return output;
}
