// Vulkan reference: Forward/ForwardWater.frag (main).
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

Texture2D<float4> albedoMap : register(t0, space1);
Texture2D<float4> normalMap : register(t1, space1);
Texture2D<float4> ormMap : register(t2, space1);
SamplerState defaultSampler : register(s3, space1);

struct StageInput
{
    float3 inWorldPos : TEXCOORD0;
    float3 inWorldNormal : TEXCOORD1;
    float2 inUV : TEXCOORD2;
    float4 inShadowPos0 : TEXCOORD3;
    float4 inShadowPos1 : TEXCOORD4;
    float4 inInstanceBaseColor : TEXCOORD5;
    float inInstanceRoughness : TEXCOORD6;
    float inInstanceMetallic : TEXCOORD7;
    nointerpolation uint inLiquidSurface : TEXCOORD8;
};

struct StageOutput
{
    float4 outColor : SV_Target0;
};

float DistributionGGX(float3 N, float3 H, float roughness)
{
    float a = roughness * roughness;
    float a2 = a * a;
    float NdotH = max(dot(N, H), 0.0f);
    float denom = ((NdotH * NdotH) * (a2 - 1.0f)) + 1.0f;
    return a2 / (((3.1415927f * denom) * denom) + 0.0001f);
}

float GeometrySchlickGGX(float NdotV, float roughness) {
    float r = roughness + 1.0;
    float k = (r * r) / 8.0;
    return NdotV / (NdotV * (1.0 - k) + k);
}

float GeometrySmith(float3 N, float3 V, float3 L, float roughness) {
    float NdotV = max(dot(N, V), 0.0);
    float NdotL = max(dot(N, L), 0.0);
    return GeometrySchlickGGX(NdotV, roughness) * GeometrySchlickGGX(NdotL, roughness);
}

float3 FresnelSchlick(float cosTheta, float3 F0) {
    return F0 + (1.0 - F0) * pow(clamp(1.0 - cosTheta, 0.0, 1.0), 5.0);
}

float SmoothEdge(float edge0, float edge1, float value)
{
    float t = saturate((value - edge0) / (edge1 - edge0));
    return t * t * (3.0f - 2.0f * t);
}

float3 basinTiles(float2 ground, float filterWidth) {
    float2 tile = ground * 6.0;
    float width = max(filterWidth, 0.003);
    float2 one = float2(1.0, 1.0);
    float2 high = tile + one * (0.5 * width);
    float2 low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    float2 parity = (abs(2.0 * frac(0.5 * low) - one) - abs(2.0 * frac(0.5 * high) - one)) / width;
    float alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    float joint = 0.028;
    float2 left = low + one * (0.5 * joint);
    float2 right = high + one * (0.5 * joint);
    float2 grout = ((floor(right) - floor(left)) * joint +
        min(frac(right), one * joint) - min(frac(left), one * joint)) / width;
    float enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    float3 enamel = lerp(float3(0.44, 0.51, 0.52), float3(0.54, 0.56, 0.53), alternating);
    return lerp(float3(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

float3 waterTransmission(float3 position, float3 normal, float3 toEye, float thickness, float curvature, float normalFootprint, bool studio) {
     float3 inside = refract(-toEye, normal, 0.7502);
     // Refract through both interfaces. A flat sheet has parallel faces;
    // a rounded drop bends the exit normal according to its measured curvature.
    float cosine = max(0.20, -dot(normal, inside));
    float rounded = clamp(0.5 * thickness * curvature, 0.0, 1.0);
    float path = min(thickness * lerp(1.0 / cosine, cosine, rounded), 3.0);
    float3 exitPoint = position + inside * path;
    float3 exitNormal = normalize(lerp(-normal, normal + 2.0 * cosine * inside, rounded));
    float3 outgoing = refract(inside, -exitNormal, 1.333);
    float2 floorHit = exitPoint.xz + outgoing.xz * max(exitPoint.y, 0.0) / max(-outgoing.y, 0.02);
     float3 transmission = exp(-float3(2.2, 0.67, 0.42) * path);
     float3 backing = float3(1.60, 1.95, 2.10);
     if (studio) {
        backing = lerp(float3(1.60, 1.95, 2.10), float3(0.68, 0.93, 1.34), smoothstep(-0.04, 0.40, outgoing.y));
         float coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(floorHit.x), abs(floorHit.y)));
         backing = lerp(backing, basinTiles(floorHit, 0.008 + 6.0 * normalFootprint * (path + max(exitPoint.y, 0.0) / max(outgoing.y * outgoing.y, 0.025))) * 4.5, coverage * (1.0 - smoothstep(-0.09, 0.0, outgoing.y)));
     }
     return backing * transmission + float3(0.11, 0.29, 0.32) * (float3(1.0, 1.0, 1.0) - transmission);
 }

 float SoftboxReflection(float3 direction, float3 center,
                        float halfWidth, float halfHeight)
{
    float centerDot = dot(direction, center);
    if (centerDot <= 0.0f) return 0.0f;
    float3 axisX = normalize(cross(float3(0.0f, 1.0f, 0.0f), center));
    float3 axisY = normalize(cross(axisX, center));
    float u = dot(direction, axisX) / centerDot;
    float v = dot(direction, axisY) / centerDot;
    float edgeX = 1.0f - SmoothEdge(halfWidth * 0.68f, halfWidth, abs(u));
    float edgeY = 1.0f - SmoothEdge(halfHeight * 0.68f, halfHeight, abs(v));
    return edgeX * edgeY;
}

float3 SampleLiquidEnvironment(float3 direction)
{
    direction = normalize(direction);
    float skyBlend = SmoothEdge(-0.12f, 0.08f, direction.y);
    float skyHeight = SmoothEdge(0.08f, 0.92f, direction.y);
    float3 horizon = float3(1.70, 1.88, 2.05);
    float3 zenith = float3(0.92, 1.18, 1.46);
    float3 ground = float3(0.32, 0.37, 0.40);
    float3 environment = lerp(ground, lerp(horizon, zenith, skyHeight), skyBlend);
    environment += float3(13.4, 13.1, 12.6) * SoftboxReflection(
        direction, normalize(float3(0.0f, 0.45f, 0.89f)), 0.85f, 0.40f);
    environment += float3(6.6, 6.9, 7.2) * SoftboxReflection(
        direction, normalize(float3(0.65f, 0.55f, -0.52f)), 0.46f, 0.38f);
    return environment;
}

StageOutput main(StageInput input)
{
    StageOutput output = (StageOutput)0;
    float t = sceneData_time;
    bool liquidSurface = input.inLiquidSurface != 0u;
    float3 dpX = ddx(input.inWorldPos);
    float3 dpY = ddy(input.inWorldPos);
    float curvature = (dot(ddx(input.inWorldNormal), dpX) + dot(ddy(input.inWorldNormal), dpY)) /
        max(dot(dpX, dpX) + dot(dpY, dpY), 1.0e-10);
    float normalFootprint = max(length(ddx(input.inWorldNormal)), length(ddy(input.inWorldNormal)));
    if (liquidSurface) {
         float3 view = normalize(sceneData_viewPos.xyz - input.inWorldPos);
         float3 surfaceNormal = normalize(input.inWorldNormal);
         float3 facing = surfaceNormal * sign(dot(surfaceNormal, view) + 1.0e-7);
         float cosine = clamp(dot(facing, view), 0.0, 1.0);
         float reflectance = 0.0204 + 0.9796 * pow(1.0 - cosine, 5.0);
         float3 reflected = SampleLiquidEnvironment(reflect(-view, facing));
         float3 transmitted = waterTransmission(input.inWorldPos, facing, view, input.inUV.x, curvature, normalFootprint, input.inLiquidSurface == 3u);
         float3 radiance = lerp(transmitted, reflected, reflectance);
        if (input.inLiquidSurface == 1u) {
            float3 light = normalize(sceneData_lightPos.xyz);
            float3 halfway = normalize(view + light);
            float spec = DistributionGGX(facing, halfway, 0.14) * GeometrySmith(facing, view, light, 0.14);
            float fresnelLight = 0.0204 + 0.9796 * pow(1.0 - clamp(dot(view, halfway), 0.0, 1.0), 5.0);
            radiance += sceneData_lightColor.rgb * fresnelLight * spec / max(4.0 * cosine, 0.001);
        }
         output.outColor = float4(radiance, 1.0);
        return output;
    }
    float3 waveNormal;
    waveNormal.x = (sin((input.inWorldPos.x * 2.0f) + (t * 1.5f)) * cos((input.inWorldPos.z * 1.8f) + (t * 1.2f))) * 0.15f;
    waveNormal.y = 1.0f;
    waveNormal.z = (cos((input.inWorldPos.x * 1.6f) + (t * 1.8f)) * sin((input.inWorldPos.z * 2.2f) + (t * 1.0f))) * 0.15f;
    float3 N = normalize(input.inWorldNormal + waveNormal);
    float3 viewDir = normalize(sceneData_viewPos.xyz - input.inWorldPos);
    float fresnel = pow(1.0f - max(dot(viewDir, N), 0.0f), 3.0f);
    float3 shallowColor = float3(0.1f, 0.6f, 0.7f);
    float3 deepColor = float3(0.02f, 0.1f, 0.3f);
    float3 waterColor = lerp(shallowColor, deepColor, fresnel.xxx) * input.inInstanceBaseColor.xyz;
    float opacity = lerp(0.4f, 0.95f, fresnel);
    float roughness = 0.05f;
    float metallic = 0.0f;
    float3 lightDir = normalize(sceneData_lightPos.xyz);
    float3 H = normalize(viewDir + lightDir);
    float3 F0 = lerp(0.04f.xxx, waterColor, metallic.xxx);
    float3 param = N;
    float3 param_1 = H;
    float param_2 = roughness;
    float NDF = DistributionGGX(param, param_1, param_2);
    float3 param_3 = N;
    float3 param_4 = viewDir;
    float3 param_5 = lightDir;
    float param_6 = roughness;
    float G = GeometrySmith(param_3, param_4, param_5, param_6);
    float param_7 = max(dot(H, viewDir), 0.0f);
    float3 param_8 = F0;
    float3 F = FresnelSchlick(param_7, param_8);
    float numerator = NDF * G;
    float denominator = ((4.0f * max(dot(N, viewDir), 0.0f)) * max(dot(N, lightDir), 0.0f)) + 0.0001f;
    float3 specular = (F * numerator) / denominator.xxx;
    float3 kS = F;
    float3 kD = (1.0f.xxx - kS) * (1.0f - metallic);
    float NdotL = max(dot(N, lightDir), 0.0f);
    float3 Lo = ((((kD * waterColor) / 3.1415927f.xxx) + specular) * sceneData_lightColor.xyz) * NdotL;
    float shadow = 1.0f;
    float3 sp0 = input.inShadowPos0.xyz / input.inShadowPos0.w.xxx;
    float3 _343 = sp0;
    float2 _348 = (_343.xy * 0.5f) + 0.5f.xx;
    sp0.x = _348.x;
    sp0.y = _348.y;
    sp0.y = 1.0f - sp0.y;
    if (((((((sp0.z > 0.0f) && (sp0.z < 1.0f)) && (sp0.x > 0.0f)) && (sp0.x < 1.0f)) && (sp0.y > 0.0f)) && (sp0.y < 1.0f)))
    {
        shadow = 0.5f + (0.5f * step(0.0f, sp0.z - 0.005f));
    }
    float3 ambient = 0.03f.xxx * waterColor;
    float3 color = ambient + Lo * shadow;
    color /= (color + 1.0f.xxx);
    color = pow(color, 0.45454547f.xxx);
    output.outColor = float4(color, opacity);
    return output;
}
