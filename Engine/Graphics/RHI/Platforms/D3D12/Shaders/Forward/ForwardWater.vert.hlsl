// Vulkan reference: Forward/ForwardWater.vert (main).
struct InstanceData
{
    row_major float4x4 transform;
    float4 baseColor;
    float roughness;
    float metallic;
    float alphaCutoff;
    float _pad;
};

ByteAddressBuffer instanceData : register(t2, space0);
cbuffer ViewData : register(b0, space0)
{
    row_major float4x4 viewData_viewProjection : packoffset(c0);
    row_major float4x4 viewData_invViewProjection : packoffset(c4);
    row_major float4x4 viewData_previousViewProjection : packoffset(c8);
};

cbuffer SceneData : register(b1, space0)
{
    row_major float4x4 sceneData_model : packoffset(c0);
    float4 sceneData_lightPos : packoffset(c4);
    float4 sceneData_lightColor : packoffset(c5);
    float4 sceneData_reflectionPlane : packoffset(c6);
    float4 sceneData_reflectionPlane2 : packoffset(c7);
    float4 sceneData_reflectionPlane3 : packoffset(c8);
    row_major float4x4 sceneData_previousModel : packoffset(c9);
    float2 sceneData_jitter : packoffset(c13);
    float2 sceneData_previousJitter : packoffset(c13.z);
    float sceneData_time : packoffset(c14);
    float sceneData_timePad : packoffset(c14.y);
    float4 sceneData_viewPos : packoffset(c15);
    row_major float4x4 sceneData_shadowMatrix0 : packoffset(c16);
    row_major float4x4 sceneData_shadowMatrix1 : packoffset(c20);
};

cbuffer PushConsts
{
    row_major float4x4 pc_transform : packoffset(c0);
    uint4 pc_flags : packoffset(c4);
};

struct StageInput
{
    float3 in_position : TEXCOORD0;
    uint in_colorTSign : TEXCOORD1;
    uint2 in_normal : TEXCOORD2;
    uint2 in_tangent : TEXCOORD3;
    float2 in_uv : TEXCOORD4;
    uint instanceID : SV_InstanceID;
};

struct StageOutput
{
    float3 outWorldPos : TEXCOORD0;
    float3 outWorldNormal : TEXCOORD1;
    float2 outUV : TEXCOORD2;
    float4 outShadowPos0 : TEXCOORD3;
    float4 outShadowPos1 : TEXCOORD4;
    float4 outInstanceBaseColor : TEXCOORD5;
    float outInstanceRoughness : TEXCOORD6;
    float outInstanceMetallic : TEXCOORD7;
    nointerpolation uint outLiquidSurface : TEXCOORD8;
    float4 positionCS : SV_Position;
};

#include "../Common/MeshNormal.hlsli"

StageOutput main(StageInput input)
{
    StageOutput output = (StageOutput)0;
    output.outLiquidSurface = pc_flags.y;
    float4x4 model;
    if (pc_flags.x != 0u)
    {
        InstanceData _81;
        _81.transform = asfloat(uint4x4(instanceData.Load4(int(input.instanceID) * 96), instanceData.Load4(int(input.instanceID) * 96 + 16), instanceData.Load4(int(input.instanceID) * 96 + 32), instanceData.Load4(int(input.instanceID) * 96 + 48)));
        _81.baseColor = asfloat(instanceData.Load4(int(input.instanceID) * 96 + 64));
        _81.roughness = asfloat(instanceData.Load(int(input.instanceID) * 96 + 80));
        _81.metallic = asfloat(instanceData.Load(int(input.instanceID) * 96 + 84));
        _81.alphaCutoff = asfloat(instanceData.Load(int(input.instanceID) * 96 + 88));
        _81._pad = asfloat(instanceData.Load(int(input.instanceID) * 96 + 92));
        InstanceData inst;
        inst.transform = _81.transform;
        inst.baseColor = _81.baseColor;
        inst.roughness = _81.roughness;
        inst.metallic = _81.metallic;
        inst.alphaCutoff = _81.alphaCutoff;
        inst._pad = _81._pad;
        model = inst.transform;
        output.outInstanceBaseColor = inst.baseColor;
        output.outInstanceRoughness = inst.roughness;
        output.outInstanceMetallic = inst.metallic;
    }
    else
    {
        model = pc_transform;
        output.outInstanceBaseColor = 1.0f.xxxx;
        output.outInstanceRoughness = 0.5f;
        output.outInstanceMetallic = 0.0f;
    }
    float4 worldPos = mul(float4(input.in_position, 1.0f), model);
    output.outWorldPos = worldPos.xyz;
    float3x3 normalMatrix = float3x3(float3(model[0].xyz), float3(model[1].xyz), float3(model[2].xyz));
    float3 rawNormal = UnpackNormal(input.in_normal);
    output.outWorldNormal = normalize(mul(rawNormal, normalMatrix));
    output.outUV = float2(input.in_uv.x, 1.0f - input.in_uv.y);
    output.positionCS = mul(worldPos, viewData_viewProjection);
    output.outShadowPos0 = mul(worldPos, sceneData_shadowMatrix0);
    output.outShadowPos1 = mul(worldPos, sceneData_shadowMatrix1);
    return output;
}
