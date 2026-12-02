#version 450 core

// T4.6.5 part 14 — Vulkan port of Forward/ForwardTransparency.metal
// Entry point: forwardWaterFS  →  main
//
// Technique: procedural water surface. No albedo texture (water color comes
// from a shallow/deep mix modulated by Fresnel). Procedural sine/cosine waves
// perturb the geometric normal. Inline PBR (Cook-Torrance specular) + hard
// shadow from shadow map 0.
//
// Descriptor set layout (matches ForwardSceneRenderer::material_set_layout_):
//   set 1 binding 0 = SampledImage albedo   (unused here, kept for layout parity)
//   set 1 binding 1 = SampledImage normal   (unused here)
//   set 1 binding 2 = SampledImage orm      (unused here)
//   set 1 binding 3 = Sampler defaultSampler
//
// Output: single BGRA8_UNorm render target (location 0). Alpha = opacity.

#extension GL_EXT_samplerless_texture_functions : enable

const float PI = 3.14159265359;

layout(set = 0, binding = 1) uniform SceneData {
    mat4 model;
    vec4 lightPos;
    vec4 lightColor;
    vec4 reflectionPlane;
    vec4 reflectionPlane2;
    vec4 reflectionPlane3;
    mat4 previousModel;
    vec2 jitter;
    vec2 previousJitter;
    float time;
    float _timePad;
    vec4 viewPos;
    mat4 shadowMatrix0;
    mat4 shadowMatrix1;
} sceneData;

layout(set = 1, binding = 0) uniform texture2D albedoMap;
layout(set = 1, binding = 1) uniform texture2D normalMap;
layout(set = 1, binding = 2) uniform texture2D ormMap;
layout(set = 1, binding = 3) uniform sampler    defaultSampler;

layout(location = 0) in vec3 inWorldPos;
layout(location = 1) in vec3 inWorldNormal;
layout(location = 2) in vec2 inUV;
layout(location = 3) in vec4 inShadowPos0;
layout(location = 4) in vec4 inShadowPos1;
layout(location = 5) in vec4 inInstanceBaseColor;
layout(location = 6) in float inInstanceRoughness;
layout(location = 7) in float inInstanceMetallic;
layout(location = 8) flat in uint inLiquidSurface;

layout(location = 0) out vec4 outColor;

float DistributionGGX(vec3 N, vec3 H, float roughness) {
    float a  = roughness * roughness;
    float a2 = a * a;
    float NdotH = max(dot(N, H), 0.0);
    float denom = NdotH * NdotH * (a2 - 1.0) + 1.0;
    return a2 / (PI * denom * denom + 0.0001);
}

float GeometrySchlickGGX(float NdotV, float roughness) {
    float r = roughness + 1.0;
    float k = (r * r) / 8.0;
    return NdotV / (NdotV * (1.0 - k) + k);
}

float GeometrySmith(vec3 N, vec3 V, vec3 L, float roughness) {
    float NdotV = max(dot(N, V), 0.0);
    float NdotL = max(dot(N, L), 0.0);
    return GeometrySchlickGGX(NdotV, roughness) * GeometrySchlickGGX(NdotL, roughness);
}

vec3 FresnelSchlick(float cosTheta, vec3 F0) {
    return F0 + (1.0 - F0) * pow(clamp(1.0 - cosTheta, 0.0, 1.0), 5.0);
}

vec3 basinTiles(vec2 ground, float filterWidth) {
    vec2 tile = ground * 6.0;
    float width = max(filterWidth, 0.003);
    vec2 one = vec2(1.0, 1.0);
    vec2 high = tile + one * (0.5 * width);
    vec2 low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    vec2 parity = (abs(2.0 * fract(0.5 * low) - one) - abs(2.0 * fract(0.5 * high) - one)) / width;
    float alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    float joint = 0.028;
    vec2 left = low + one * (0.5 * joint);
    vec2 right = high + one * (0.5 * joint);
    vec2 grout = ((floor(right) - floor(left)) * joint +
        min(fract(right), one * joint) - min(fract(left), one * joint)) / width;
    float enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    vec3 enamel = mix(vec3(0.44, 0.51, 0.52), vec3(0.54, 0.56, 0.53), alternating);
    return mix(vec3(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

vec3 waterTransmission(vec3 position, vec3 normal, vec3 toEye, float thickness, float curvature, float normalFootprint, bool studio) {
    vec3 inside = refract(-toEye, normal, 0.7502);
    // Refract through both interfaces. A flat sheet has parallel faces;
    // a rounded drop bends the exit normal according to its measured curvature.
    float cosine = max(0.20, -dot(normal, inside));
    float rounded = clamp(0.5 * thickness * curvature, 0.0, 1.0);
    float path = min(thickness * mix(1.0 / cosine, cosine, rounded), 3.0);
    vec3 exitPoint = position + inside * path;
    vec3 exitNormal = normalize(mix(-normal, normal + 2.0 * cosine * inside, rounded));
    vec3 outgoing = refract(inside, -exitNormal, 1.333);
    vec2 floorHit = exitPoint.xz + outgoing.xz * max(exitPoint.y, 0.0) / max(-outgoing.y, 0.02);
    vec3 transmission = exp(-vec3(2.2, 0.67, 0.42) * path);
    vec3 backing = vec3(1.60, 1.95, 2.10);
    if (studio) {
        backing = mix(vec3(1.60, 1.95, 2.10), vec3(0.68, 0.93, 1.34), smoothstep(-0.04, 0.40, outgoing.y));
        float coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(floorHit.x), abs(floorHit.y)));
        backing = mix(backing, basinTiles(floorHit, 0.008 + 6.0 * normalFootprint * (path + max(exitPoint.y, 0.0) / max(outgoing.y * outgoing.y, 0.025))) * 4.5, coverage * (1.0 - smoothstep(-0.09, 0.0, outgoing.y)));
    }
    return backing * transmission + vec3(0.11, 0.29, 0.32) * (vec3(1.0, 1.0, 1.0) - transmission);
}

float SoftboxReflection(vec3 direction, vec3 center, float halfWidth, float halfHeight) {
    float centerDot = dot(direction, center);
    if (centerDot <= 0.0) return 0.0;
    vec3 axisX = normalize(cross(vec3(0.0, 1.0, 0.0), center));
    vec3 axisY = normalize(cross(axisX, center));
    float u = dot(direction, axisX) / centerDot;
    float v = dot(direction, axisY) / centerDot;
    float edgeX = 1.0 - smoothstep(halfWidth * 0.68, halfWidth, abs(u));
    float edgeY = 1.0 - smoothstep(halfHeight * 0.68, halfHeight, abs(v));
    return edgeX * edgeY;
}

vec3 SampleLiquidEnvironment(vec3 direction) {
    direction = normalize(direction);
    float skyBlend = smoothstep(-0.12, 0.08, direction.y);
    float skyHeight = smoothstep(0.08, 0.92, direction.y);
    vec3 horizon = vec3(1.70, 1.88, 2.05);
    vec3 zenith = vec3(0.92, 1.18, 1.46);
    vec3 ground = vec3(0.32, 0.37, 0.40);
    vec3 environment = mix(ground, mix(horizon, zenith, skyHeight), skyBlend);
    environment += vec3(13.4, 13.1, 12.6) * SoftboxReflection(
        direction, normalize(vec3(0.0, 0.45, 0.89)), 0.85, 0.40);
    environment += vec3(6.6, 6.9, 7.2) * SoftboxReflection(
        direction, normalize(vec3(0.65, 0.55, -0.52)), 0.46, 0.38);
    return environment;
}

void main() {
    float t = sceneData.time;
    bool liquidSurface = inLiquidSurface != 0u;

    vec3 dpX = dFdx(inWorldPos);
    vec3 dpY = dFdy(inWorldPos);
    float curvature = (dot(dFdx(inWorldNormal), dpX) + dot(dFdy(inWorldNormal), dpY)) /
        max(dot(dpX, dpX) + dot(dpY, dpY), 1.0e-10);
    float normalFootprint = max(length(dFdx(inWorldNormal)), length(dFdy(inWorldNormal)));
    if (liquidSurface) {
        vec3 view = normalize(sceneData.viewPos.xyz - inWorldPos);
        vec3 surfaceNormal = normalize(inWorldNormal);
        vec3 facing = surfaceNormal * sign(dot(surfaceNormal, view) + 1.0e-7);
        float cosine = clamp(dot(facing, view), 0.0, 1.0);
        float reflectance = 0.0204 + 0.9796 * pow(1.0 - cosine, 5.0);
        vec3 reflected = SampleLiquidEnvironment(reflect(-view, facing));
        vec3 transmitted = waterTransmission(inWorldPos, facing, view, inUV.x, curvature, normalFootprint, inLiquidSurface == 3u);
        vec3 radiance = mix(transmitted, reflected, reflectance);
        if (inLiquidSurface == 1u) {
            vec3 light = normalize(sceneData.lightPos.xyz);
            vec3 halfway = normalize(view + light);
            float spec = DistributionGGX(facing, halfway, 0.14) * GeometrySmith(facing, view, light, 0.14);
            float fresnelLight = 0.0204 + 0.9796 * pow(1.0 - clamp(dot(view, halfway), 0.0, 1.0), 5.0);
            radiance += sceneData.lightColor.rgb * fresnelLight * spec / max(4.0 * cosine, 0.001);
        }
        outColor = vec4(radiance, 1.0);
        return;
    }
    // Procedural wave perturbation (matches Metal reference exactly).
    vec3 waveNormal;
    waveNormal.x = sin(inWorldPos.x * 2.0 + t * 1.5) * cos(inWorldPos.z * 1.8 + t * 1.2) * 0.15;
    waveNormal.y = 1.0;
    waveNormal.z = cos(inWorldPos.x * 1.6 + t * 1.8) * sin(inWorldPos.z * 2.2 + t * 1.0) * 0.15;
    vec3 N = normalize(inWorldNormal + waveNormal);

    vec3 viewDir  = normalize(sceneData.viewPos.xyz - inWorldPos);
    float fresnel = pow(1.0 - max(dot(viewDir, N), 0.0), 3.0);

    vec3 shallowColor = vec3(0.1, 0.6, 0.7);
    vec3 deepColor    = vec3(0.02, 0.1, 0.3);
    vec3 waterColor   = mix(shallowColor, deepColor, fresnel) * inInstanceBaseColor.rgb;

    float opacity   = mix(0.4, 0.95, fresnel);
    float roughness = 0.05;
    float metallic  = 0.0;

    vec3 lightDir = normalize(sceneData.lightPos.xyz);
    vec3 H        = normalize(viewDir + lightDir);

    vec3 F0 = mix(vec3(0.04), waterColor, metallic);
    float NDF = DistributionGGX(N, H, roughness);
    float G   = GeometrySmith(N, viewDir, lightDir, roughness);
    vec3 F    = FresnelSchlick(max(dot(H, viewDir), 0.0), F0);

    float numerator   = NDF * G;  // scalar NDF/G; F is vec3 — multiply per-channel below
    float denominator = 4.0 * max(dot(N, viewDir), 0.0) * max(dot(N, lightDir), 0.0) + 0.0001;
    vec3 specular = (numerator * F) / denominator;

    vec3 kS = F;
    vec3 kD = (1.0 - kS) * (1.0 - metallic);
    float NdotL = max(dot(N, lightDir), 0.0);
    vec3 Lo = (kD * waterColor / PI + specular) * sceneData.lightColor.rgb * NdotL;

    // Hard shadow from cascade 0 (UV + Y-flip to match Metal pipeline convention).
    float shadow = 1.0;
    vec3 sp0 = inShadowPos0.xyz / inShadowPos0.w;
    sp0.xy = sp0.xy * 0.5 + 0.5;
    sp0.y = 1.0 - sp0.y;
    if (sp0.z > 0.0 && sp0.z < 1.0 && sp0.x > 0.0 && sp0.x < 1.0 && sp0.y > 0.0 && sp0.y < 1.0) {
        shadow = 0.5 + 0.5 * step(0.0, sp0.z - 0.005);
    }

    vec3 ambient = vec3(0.03) * waterColor;
    vec3 color = ambient + Lo * shadow;
    color = color / (color + vec3(1.0));
    color = pow(color, vec3(1.0 / 2.2));

    outColor = vec4(color, opacity);
}
