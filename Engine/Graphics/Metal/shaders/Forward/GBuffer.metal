#include <metal_stdlib>
using namespace metal;

#define RHI_ENABLE_PBR
#include "RHIShaderCommon.metal"

constant float InvIntervals = 2.f / ((1 << 16) - 1);

struct VertexOut {
    float4 position [[position]];
    float3 worldPos;
    float3 worldNormal;
    float3 worldTangent;
    float3 worldBitangent;
    float2 uv;
    float4 currentPos;
    float4 previousPos;
    float4 instanceBaseColor;
    float  instanceRoughness;
    float  instanceMetallic;
    float  instanceTransmission;  // P2-B: 透光材质掩码
};

struct FragmentOut {
    float4 albedo [[color(0)]];
    float4 normal [[color(1)]];
    float4 orm [[color(2)]];
    float2 velocity [[color(3)]];
};

struct SceneData {
    float4x4 model;
    float4 lightPos;
    float4 lightColor;
    float4 reflectionPlane;
    float4 reflectionPlane2;
    float4 reflectionPlane3;
    float4x4 previousModel;
    float2 jitter;
    float2 previousJitter;
    float  time;
    float  _timePad;
    float4 viewPos;
    float4x4 shadowMatrix0;
    float4x4 shadowMatrix1;
};

struct PushConsts {
    float4x4 model;
    uint use_instances;
    uint _pad[3];
};

#include "InstanceData.metal"

struct ViewData {
    float4x4 viewProjection;
    float4x4 invViewProjection; // Added to match C++
    float4x4 previousViewProjection;
};

struct VertexElement {
    uint            ColorTSign; 
    packed_ushort2  Normal; 
    packed_ushort2  Tangent; 
    packed_float2   UV;
};

struct VertexInput {
    packed_float3 position;
    VertexElement element;
};

// Helper Functions
float3 UnpackNormal(packed_ushort2 p, float normalZSign) {
    float2 f = float2(p);
    f = f * InvIntervals - 1.0f;
    float d = dot(f, f);
    if (d > 1.0f) {
        // Invalid/Zeroed data fallback
        return float3(0.0f, 0.0f, normalZSign);
    }
    float z = sqrt(max(0.0f, 1.0f - d));
    return float3(f.x, f.y, z * normalZSign); // Z sign from ColorTSign bit 25
}

vertex VertexOut vertexMain(
    uint vertexId [[vertex_id]],
    uint instanceId [[instance_id]],
    constant ViewData& viewData [[buffer(0)]],
    constant SceneData& sceneData [[buffer(1)]],
    constant PushConsts& pushConsts [[buffer(2)]],
    constant InstanceData* instanceData [[buffer(3)]],
    constant VertexInput* vertices [[buffer(20)]]
) {
    VertexOut out;

    // Select instance data or push constant fallback
    float4x4 model;
    if (pushConsts.use_instances != 0) {
        InstanceData inst = instanceData[instanceId];
        model = inst.transform;
        out.instanceBaseColor  = inst.baseColor;
        out.instanceRoughness  = inst.roughness;
        out.instanceMetallic   = inst.metallic;
        out.instanceTransmission = inst.transmission;
    } else {
        model = pushConsts.model;
        out.instanceBaseColor  = float4(1.0, 1.0, 1.0, 1.0);
        out.instanceRoughness  = 0.5;
        out.instanceMetallic   = 0.0;
        out.instanceTransmission = 0.0;
    }

    // Position
    float3 rawPos = vertices[vertexId].position;

    // Element
    VertexElement element = vertices[vertexId].element;

    // Unpack Normal
    packed_ushort2 packedN = element.Normal;
    float normalZSign = (element.ColorTSign >> 25u) & 1u != 0u ? 1.0f : -1.0f;
    float3 rawNormal = UnpackNormal(packedN, normalZSign);

    // Unpack Tangent
    packed_ushort2 packedT = element.Tangent;
    float3 rawTangent = UnpackNormal(packedT, 1.0f); // Tangent uses same encoding
    
    // Unpack UV
    float2 rawUV = element.UV;
    
    // Sign from ColorTSign
    // uint colorTSign = element.ColorTSign;
    // float sign = (colorTSign & 0x1) ? -1.0 : 1.0; // Assume sign bit
    
    // Use Model Matrix
    float4 worldPos = model * float4(rawPos, 1.0);

    out.worldPos = worldPos.xyz;

    // Transform Normal to World Space
    float3x3 normalMatrix = float3x3(model[0].xyz, model[1].xyz, model[2].xyz);
    out.worldNormal = normalize(normalMatrix * rawNormal);
    
    // Transform Tangent to World Space
    out.worldTangent = normalize(normalMatrix * rawTangent);
    
    // Calculate Bitangent
    // Using reconstructed tangent frame
    // out.worldBitangent = cross(out.worldNormal, out.worldTangent) * sign;
    // For now, simple cross
    out.worldBitangent = cross(out.worldNormal, out.worldTangent);
    
    out.uv = float2(rawUV.x, 1.0 - rawUV.y);
    
    out.position = viewData.viewProjection * worldPos;
    
    // TAA Jitter
    float4 currentPos = out.position;
    // Apply Jitter only if TAA is enabled
    // out.position.xy += sceneData.jitter * out.position.w; 
    
    out.currentPos = currentPos;
    out.previousPos = viewData.previousViewProjection * (sceneData.previousModel * float4(rawPos, 1.0));
    
    return out;
}

fragment FragmentOut fragmentMain(
    VertexOut in [[stage_in]],
    constant SceneData& sceneData [[buffer(1)]],
    texture2d<float> albedoMap [[texture(0)]],
    texture2d<float> normalMap [[texture(1)]],
    texture2d<float> ormMap [[texture(2)]],
    sampler defaultSampler [[sampler(3)]]
) {
    FragmentOut out;
    
    // Debug: Visualize Vertex Data State
    /*
    if (in.uv.x > 0.5) {
        // Valid Data: Yellow
        out.albedo = float4(1.0, 1.0, 0.0, 1.0);
        // Also show Normal to verify unpacking
        // out.albedo = float4(in.worldNormal * 0.5 + 0.5, 1.0);
    } else {
        // Invalid Data (Zero): Red
        out.albedo = float4(1.0, 0.0, 0.0, 1.0);
    }
    */
    
    // DEBUG: Visualize UV Checkerboard to verify geometry and UV scale
    // float2 checkUV = in.uv * 10.0;
    // float check = fmod(floor(checkUV.x) + floor(checkUV.y), 2.0);
    // out.albedo = float4(check, check, check, 1.0);

    // out.albedo = float4(in.worldNormal * 0.5 + 0.5, 1.0);

    // DEBUG: Output UV as color
    // out.albedo = float4(in.uv, 0.0, 1.0);
    
    // DEBUG: Force Red to verify GBuffer execution and data flow
    // out.albedo = float4(1.0, 0.0, 0.0, 1.0);

    // Standard PBR Sampling
    float4 albedoSample = albedoMap.sample(defaultSampler, in.uv);
    out.albedo = albedoSample * in.instanceBaseColor;
    
    // ORM Sampling (AO, Roughness, Metallic)
    // Sponza might not have ORM, or it might be separate.
    // If texture is missing/black, we need defaults.
    float4 ormSample = ormMap.sample(defaultSampler, in.uv);
    
    // Default Fallback if ORM is black (likely missing)
    if (length(ormSample.rgb) < 0.01) {
        out.orm = float4(1.0, in.instanceRoughness, in.instanceMetallic, in.instanceTransmission);
    } else {
        out.orm = float4(ormSample.r,
                         ormSample.g * in.instanceRoughness,
                         ormSample.b * in.instanceMetallic,
                         in.instanceTransmission);
        out.orm.r = max(out.orm.r, 0.1);
    }
    
    // Normal Mapping
    float3 normalSample = normalMap.sample(defaultSampler, in.uv).rgb;
    // If normal map is present (not black/blue-ish default), use it
    // Flat normal is (0.5, 0.5, 1.0). Length ~1.22.
    // Black is (0,0,0). Length 0.
    if (length(normalSample) > 0.1) {
        float3 normal = normalSample * 2.0 - 1.0;
        float3 N = normalize(in.worldNormal);
        float3 T = normalize(in.worldTangent);
        float3 B = cross(N, T); 
        float3x3 TBN = float3x3(T, B, N);
        out.normal = float4(normalize(TBN * normal) * 0.5 + 0.5, 1.0);
    } else {
        // Fallback to vertex normal
        out.normal = float4(normalize(in.worldNormal) * 0.5 + 0.5, 1.0);
    }

    // Opaque packed emission uses albedo alpha for 1 - mask, never opacity.
    if (in.instanceBaseColor.a < 0.0) {
        out.albedo.a = 1.0;
        out.normal.a = albedoSample.a;
    }

    // Calculate Velocity
    // Convert to NDC
    float2 currentNDC = in.currentPos.xy / in.currentPos.w;
    float2 previousNDC = in.previousPos.xy / in.previousPos.w;
    
    // Remove Jitter to get pure geometric motion
    // We want the velocity to be 0 for static objects, so we must remove the jitter offset
    float2 currentNDC_NoJitter = currentNDC - sceneData.jitter;
    float2 previousNDC_NoJitter = previousNDC - sceneData.previousJitter;
    
    out.velocity = (currentNDC_NoJitter - previousNDC_NoJitter) * 0.5;
    
    return out;
}
