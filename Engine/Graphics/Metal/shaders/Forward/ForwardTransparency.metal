#include <metal_stdlib>
using namespace metal;

#define RHI_ENABLE_PBR
#include "RHIShaderCommon.metal"

constant float InvIntervals = 2.f / ((1 << 16) - 1);

struct VertexOut {
    float4 position [[position]];
    float3 worldPos;
    float3 worldNormal;
    float2 uv;
    float4 shadowPos0;
    float4 shadowPos1;
    float4 instanceBaseColor;
    float  instanceRoughness;
    float  instanceMetallic;
    uint   liquidSurface [[flat]];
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
    float4x4 invViewProjection;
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

float3 UnpackNormal(packed_ushort2 p, float normalZSign) {
    float2 f = float2(p);
    f = f * InvIntervals - 1.0f;
    float d = dot(f, f);
    if (d > 1.0f) return float3(0.0f, 0.0f, normalZSign);
    float z = sqrt(max(0.0f, 1.0f - d));
    return float3(f.x, f.y, z * normalZSign); // Z sign from ColorTSign bit 25
}

float3 basinTiles(float2 ground, float filterWidth) {
    float2 tile = ground * 6.0;
    float width = max(filterWidth, 0.003);
    float2 one = float2(1.0, 1.0);
    float2 high = tile + one * (0.5 * width);
    float2 low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    float2 parity = (abs(2.0 * fract(0.5 * low) - one) - abs(2.0 * fract(0.5 * high) - one)) / width;
    float alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    float joint = 0.028;
    float2 left = low + one * (0.5 * joint);
    float2 right = high + one * (0.5 * joint);
    float2 grout = ((floor(right) - floor(left)) * joint +
        min(fract(right), one * joint) - min(fract(left), one * joint)) / width;
    float enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    float3 enamel = mix(float3(0.44, 0.51, 0.52), float3(0.54, 0.56, 0.53), alternating);
    return mix(float3(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

float3 waterTransmission(float3 position, float3 normal, float3 toEye, float thickness, float curvature, float normalFootprint, bool studio) {
    float3 inside = refract(-toEye, normal, 0.7502);
    // Refract through both interfaces. A flat sheet has parallel faces;
    // a rounded drop bends the exit normal according to its measured curvature.
    float cosine = max(0.20, -dot(normal, inside));
    float rounded = clamp(0.5 * thickness * curvature, 0.0, 1.0);
    float path = min(thickness * mix(1.0 / cosine, cosine, rounded), 3.0);
    float3 exitPoint = position + inside * path;
    float3 exitNormal = normalize(mix(-normal, normal + 2.0 * cosine * inside, rounded));
    float3 outgoing = refract(inside, -exitNormal, 1.333);
    float2 floorHit = exitPoint.xz + outgoing.xz * max(exitPoint.y, 0.0) / max(-outgoing.y, 0.02);
    float3 transmission = exp(-float3(2.2, 0.67, 0.42) * path);
    float3 backing = float3(1.60, 1.95, 2.10);
    if (studio) {
        backing = mix(float3(1.60, 1.95, 2.10), float3(0.68, 0.93, 1.34), smoothstep(-0.04, 0.40, outgoing.y));
        float coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(floorHit.x), abs(floorHit.y)));
        backing = mix(backing, basinTiles(floorHit, 0.008 + 6.0 * normalFootprint * (path + max(exitPoint.y, 0.0) / max(outgoing.y * outgoing.y, 0.025))) * 4.5, coverage * (1.0 - smoothstep(-0.09, 0.0, outgoing.y)));
    }
    return backing * transmission + float3(0.11, 0.29, 0.32) * (float3(1.0, 1.0, 1.0) - transmission);
}

float softboxReflection(float3 direction, float3 center,
                        float halfWidth, float halfHeight) {
    float centerDot = dot(direction, center);
    if (centerDot <= 0.0f) return 0.0f;
    float3 axisX = normalize(cross(float3(0.0f, 1.0f, 0.0f), center));
    float3 axisY = normalize(cross(axisX, center));
    float u = dot(direction, axisX) / centerDot;
    float v = dot(direction, axisY) / centerDot;
    float edgeX = 1.0f - smoothstep(halfWidth * 0.68f, halfWidth, abs(u));
    float edgeY = 1.0f - smoothstep(halfHeight * 0.68f, halfHeight, abs(v));
    return edgeX * edgeY;
}

float3 sampleLiquidEnvironment(float3 direction) {
    direction = normalize(direction);
    float skyBlend = smoothstep(-0.12f, 0.08f, direction.y);
    float skyHeight = smoothstep(0.08f, 0.92f, direction.y);
    float3 horizon = float3(1.70, 1.88, 2.05);
    float3 zenith = float3(0.92, 1.18, 1.46);
    float3 ground = float3(0.32, 0.37, 0.40);
    float3 environment = mix(ground, mix(horizon, zenith, skyHeight), skyBlend);
    environment += float3(13.4, 13.1, 12.6) * softboxReflection(
        direction, normalize(float3(0.0f, 0.45f, 0.89f)), 0.85f, 0.40f);
    environment += float3(6.6, 6.9, 7.2) * softboxReflection(
        direction, normalize(float3(0.65f, 0.55f, -0.52f)), 0.46f, 0.38f);
    return environment;
}

// === Water Forward ===

vertex VertexOut forwardWaterVS(
    uint vertexId [[vertex_id]],
    uint instanceId [[instance_id]],
    constant ViewData& viewData [[buffer(0)]],
    constant SceneData& sceneData [[buffer(1)]],
    constant PushConsts& pushConsts [[buffer(2)]],
    constant InstanceData* instanceData [[buffer(3)]],
    constant VertexInput* vertices [[buffer(20)]]
) {
    VertexOut out;
    out.liquidSurface = pushConsts._pad[0];
    float4x4 model;
    if (pushConsts.use_instances != 0) {
        InstanceData inst = instanceData[instanceId];
        model = inst.transform;
        out.instanceBaseColor  = inst.baseColor;
        out.instanceRoughness  = inst.roughness;
        out.instanceMetallic   = inst.metallic;
    } else {
        model = pushConsts.model;
        out.instanceBaseColor  = float4(1.0, 1.0, 1.0, 1.0);
        out.instanceRoughness  = 0.5;
        out.instanceMetallic   = 0.0;
    }

    float3 rawPos = vertices[vertexId].position;
    float4 worldPos = model * float4(rawPos, 1.0);
    out.worldPos = worldPos.xyz;

    float normalZSign = (((vertices[vertexId].element).ColorTSign >> 25u) & 1u) != 0u ? 1.0f : -1.0f;
    float3 rawNormal = UnpackNormal(vertices[vertexId].element.Normal, normalZSign);
    float3x3 normalMatrix = float3x3(model[0].xyz, model[1].xyz, model[2].xyz);
    out.worldNormal = normalize(normalMatrix * rawNormal);

    out.uv = float2(vertices[vertexId].element.UV.x, 1.0 - vertices[vertexId].element.UV.y);
    out.position = viewData.viewProjection * worldPos;
    out.shadowPos0 = sceneData.shadowMatrix0 * worldPos;
    out.shadowPos1 = sceneData.shadowMatrix1 * worldPos;
    return out;
}

fragment float4 forwardWaterFS(
    VertexOut in [[stage_in]],
    constant SceneData& sceneData [[buffer(1)]],
    texture2d<float> albedoMap [[texture(0)]],
    texture2d<float> normalMap [[texture(1)]],
    texture2d<float> ormMap [[texture(2)]],
    sampler defaultSampler [[sampler(3)]]
) {
    float t = sceneData.time;
    bool liquidSurface = in.liquidSurface != 0u;
    float3 dpX = dfdx(in.worldPos);
    float3 dpY = dfdy(in.worldPos);
    float curvature = (dot(dfdx(in.worldNormal), dpX) + dot(dfdy(in.worldNormal), dpY)) /
        max(dot(dpX, dpX) + dot(dpY, dpY), 1.0e-10);
    float normalFootprint = max(length(dfdx(in.worldNormal)), length(dfdy(in.worldNormal)));
    if (liquidSurface) {
        float3 view = normalize(sceneData.viewPos.xyz - in.worldPos);
        float3 surfaceNormal = normalize(in.worldNormal);
        float3 facing = surfaceNormal * sign(dot(surfaceNormal, view) + 1.0e-7);
        float cosine = clamp(dot(facing, view), 0.0, 1.0);
        float reflectance = 0.0204 + 0.9796 * pow(1.0 - cosine, 5.0);
        float3 reflected = sampleLiquidEnvironment(reflect(-view, facing));
        float3 transmitted = waterTransmission(in.worldPos, facing, view, in.uv.x, curvature, normalFootprint, in.liquidSurface == 3u);
        float3 radiance = mix(transmitted, reflected, reflectance);
        if (in.liquidSurface == 1u) {
            float3 light = normalize(sceneData.lightPos.xyz);
            float3 halfway = normalize(view + light);
            float spec = DistributionGGX(facing, halfway, 0.14) * GeometrySmith(facing, view, light, 0.14);
            float fresnelLight = 0.0204 + 0.9796 * pow(1.0 - clamp(dot(view, halfway), 0.0, 1.0), 5.0);
            radiance += sceneData.lightColor.rgb * fresnelLight * spec / max(4.0 * cosine, 0.001);
        }
        return float4(radiance, 1.0);
    }
    float3 waveNormal;
    waveNormal.x = sin(in.worldPos.x * 2.0 + t * 1.5) * cos(in.worldPos.z * 1.8 + t * 1.2) * 0.15;
    waveNormal.y = 1.0;
    waveNormal.z = cos(in.worldPos.x * 1.6 + t * 1.8) * sin(in.worldPos.z * 2.2 + t * 1.0) * 0.15;
    float3 N = normalize(in.worldNormal + waveNormal);

    float3 viewDir = normalize(sceneData.viewPos.xyz - in.worldPos);
    float fresnel = pow(1.0 - max(dot(viewDir, N), 0.0), 3.0);

    float3 shallowColor = float3(0.1, 0.6, 0.7);
    float3 deepColor = float3(0.02, 0.1, 0.3);
    float3 waterColor = mix(shallowColor, deepColor, fresnel) * in.instanceBaseColor.rgb;

    float opacity = mix(0.4, 0.95, fresnel);
    float roughness = 0.05;
    float metallic = 0.0;

    float3 lightDir = normalize(sceneData.lightPos.xyz);
    float3 H = normalize(viewDir + lightDir);

    float3 F0 = mix(float3(0.04), waterColor, metallic);
    float NDF = DistributionGGX(N, H, roughness);
    float G = GeometrySmith(N, viewDir, lightDir, roughness);
    float3 F = FresnelSchlick(max(dot(H, viewDir), 0.0), F0);

    float3 numerator = NDF * G * F;
    float denominator = 4.0 * max(dot(N, viewDir), 0.0) * max(dot(N, lightDir), 0.0) + 0.0001;
    float3 specular = numerator / denominator;

    float3 kS = F;
    float3 kD = (1.0 - kS) * (1.0 - metallic);
    float NdotL = max(dot(N, lightDir), 0.0);
    float3 Lo = (kD * waterColor / PI + specular) * sceneData.lightColor.rgb * NdotL;

    // Shadow
    float shadow = 1.0;
    float3 sp0 = in.shadowPos0.xyz / in.shadowPos0.w;
    sp0.xy = sp0.xy * 0.5 + 0.5;
    sp0.y = 1.0 - sp0.y;
    if (sp0.z > 0.0 && sp0.z < 1.0 && sp0.x > 0.0 && sp0.x < 1.0 && sp0.y > 0.0 && sp0.y < 1.0) {
        shadow = 0.5 + 0.5 * step(0.0, sp0.z - 0.005);
    }

    float3 ambient = float3(0.03) * waterColor;
    float3 color = ambient + Lo * shadow;
    color = color / (color + float3(1.0));
    color = pow(color, float3(1.0 / 2.2));

    return float4(color, opacity);
}

// === Transparent Forward ===

vertex VertexOut forwardTransparentVS(
    uint vertexId [[vertex_id]],
    uint instanceId [[instance_id]],
    constant ViewData& viewData [[buffer(0)]],
    constant SceneData& sceneData [[buffer(1)]],
    constant PushConsts& pushConsts [[buffer(2)]],
    constant InstanceData* instanceData [[buffer(3)]],
    constant VertexInput* vertices [[buffer(20)]]
) {
    VertexOut out;
    out.liquidSurface = 0u;
    float4x4 model;
    if (pushConsts.use_instances != 0) {
        InstanceData inst = instanceData[instanceId];
        model = inst.transform;
        out.instanceBaseColor  = inst.baseColor;
        out.instanceRoughness  = inst.roughness;
        out.instanceMetallic   = inst.metallic;
    } else {
        model = pushConsts.model;
        out.instanceBaseColor  = float4(1.0, 1.0, 1.0, 1.0);
        out.instanceRoughness  = 0.5;
        out.instanceMetallic   = 0.0;
    }

    float3 rawPos = vertices[vertexId].position;
    float4 worldPos = model * float4(rawPos, 1.0);
    out.worldPos = worldPos.xyz;

    float normalZSign = (((vertices[vertexId].element).ColorTSign >> 25u) & 1u) != 0u ? 1.0f : -1.0f;
    float3 rawNormal = UnpackNormal(vertices[vertexId].element.Normal, normalZSign);
    float3x3 normalMatrix = float3x3(model[0].xyz, model[1].xyz, model[2].xyz);
    out.worldNormal = normalize(normalMatrix * rawNormal);

    out.uv = float2(vertices[vertexId].element.UV.x, 1.0 - vertices[vertexId].element.UV.y);
    out.position = viewData.viewProjection * worldPos;
    out.shadowPos0 = sceneData.shadowMatrix0 * worldPos;
    out.shadowPos1 = sceneData.shadowMatrix1 * worldPos;
    return out;
}

fragment float4 forwardTransparentFS(
    VertexOut in [[stage_in]],
    constant SceneData& sceneData [[buffer(1)]],
    texture2d<float> albedoMap [[texture(0)]],
    texture2d<float> normalMap [[texture(1)]],
    texture2d<float> ormMap [[texture(2)]],
    sampler defaultSampler [[sampler(3)]]
) {
    float4 albedoSample = albedoMap.sample(defaultSampler, in.uv);
    float3 albedo = albedoSample.rgb * in.instanceBaseColor.rgb;
    float alpha = albedoSample.a * in.instanceBaseColor.a;

    float4 ormSample = ormMap.sample(defaultSampler, in.uv);
    float roughness = in.instanceRoughness;
    float metallic = in.instanceMetallic;
    if (length(ormSample.rgb) > 0.01) {
        roughness = ormSample.g * in.instanceRoughness;
        metallic = ormSample.b * in.instanceMetallic;
    }
    roughness = max(roughness, 0.04);

    float3 N = normalize(in.worldNormal);
    float3 normalSample = normalMap.sample(defaultSampler, in.uv).rgb;
    if (length(normalSample) > 0.1) {
        float3 tangent = normalize(cross(N, float3(0, 1, 0)));
        if (length(cross(N, float3(0, 1, 0))) < 0.01f)
            tangent = normalize(cross(N, float3(1, 0, 0)));
        float3 bitangent = cross(N, tangent);
        float3x3 TBN = float3x3(tangent, bitangent, N);
        N = normalize(TBN * (normalSample * 2.0 - 1.0));
    }

    float3 lightDir = normalize(sceneData.lightPos.xyz);
    float3 viewDir = normalize(sceneData.viewPos.xyz - in.worldPos);
    float3 H = normalize(viewDir + lightDir);

    float3 F0 = mix(float3(0.04), albedo, metallic);
    float NDF = DistributionGGX(N, H, roughness);
    float G = GeometrySmith(N, viewDir, lightDir, roughness);
    float3 F = FresnelSchlick(max(dot(H, viewDir), 0.0), F0);

    float3 numerator = NDF * G * F;
    float denominator = 4.0 * max(dot(N, viewDir), 0.0) * max(dot(N, lightDir), 0.0) + 0.0001;
    float3 specular = numerator / denominator;

    float3 kS = F;
    float3 kD = (1.0 - kS) * (1.0 - metallic);
    float NdotL = max(dot(N, lightDir), 0.0);
    float3 Lo = (kD * albedo / PI + specular) * sceneData.lightColor.rgb * NdotL;

    // Shadow
    float shadow = 1.0;
    float3 sp0 = in.shadowPos0.xyz / in.shadowPos0.w;
    sp0.xy = sp0.xy * 0.5 + 0.5;
    sp0.y = 1.0 - sp0.y;
    if (sp0.z > 0.0 && sp0.z < 1.0 && sp0.x > 0.0 && sp0.x < 1.0 && sp0.y > 0.0 && sp0.y < 1.0) {
        shadow = 0.5 + 0.5 * step(0.0, sp0.z - 0.005);
    }

    float3 ambient = float3(0.03) * albedo;
    float3 color = ambient + Lo * shadow;

    color = color / (color + float3(1.0));
    color = pow(color, float3(1.0 / 2.2));

    return float4(color, alpha);
}
