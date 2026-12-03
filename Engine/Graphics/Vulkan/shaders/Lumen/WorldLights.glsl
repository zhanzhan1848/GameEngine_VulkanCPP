// Explicit scene lights in world metres. The same std430 record and incident
// illumination are consumed by deferred PBR and Surface Cache Lambert shading.
#include "../Lumen/AnalyticLightVisibility.glsl"

struct WorldLightRecord {
    vec4 positionRange;
    vec4 colorIntensity;
    vec4 directionOuter;
    vec4 coneBias;
    uvec4 identity;
    vec4 halfRightArea;
    vec4 halfUpSides;
};
layout(set=0, binding=WORLD_TABLE_BINDING, std430) readonly buffer WorldLights {
    uvec4 header; // version, count, geometryReady, reserved
    WorldLightRecord records[];
} worldLights;

#ifdef PRIMAL_WORLD_SHADOW_ATLAS
#include "../Lumen/WorldShadowAtlas.glsl"
#endif

uint worldLightCount() {
    return (worldLights.header.x & 0xffffu) == 2u
        ? min(worldLights.header.y, uint(worldLights.records.length())) : 0u;
}

const uint rectSampleSide = 8u;
const uint rectSampleCount = rectSampleSide * rectSampleSide;

uint worldLightSampleCount(uint index) {
    return worldLights.records[index].identity.y == 3u ? rectSampleCount : 1u;
}

bool worldLightSample(uint index, uint sampleIndex, vec3 world, vec3 normal, out vec3 L, out vec3 incoming) {
    WorldLightRecord light = worldLights.records[index];
    uint type = light.identity.y;
    float attenuation = 1.0;
    vec3 source = light.positionRange.xyz;
    if (type == 3u) {
        vec2 cell = vec2(sampleIndex % rectSampleSide, sampleIndex / rectSampleSide);
        vec2 uv = (cell + vec2(0.5)) * (2.0 / float(rectSampleSide)) - 1.0;
        source += uv.x * light.halfRightArea.xyz + uv.y * light.halfUpSides.xyz;
    }
    if (type == 0u) {
        if (dot(light.directionOuter.xyz, light.directionOuter.xyz) < 1e-12) return false;
        L = -normalize(light.directionOuter.xyz);
    } else {
        vec3 delta = source - world;
        float d2 = dot(delta, delta);
        float radius = light.positionRange.w;
        if (d2 <= 1e-12 || (radius > 0.0 && d2 >= radius * radius)) return false;
        L = delta * inversesqrt(d2);
        if (light.identity.w != 0u) {
            // 1 cm inverse-square regularization. Non-positive range disables
            // the distance window for calibrated fixtures and unbounded lights.
            attenuation = 1.0 / max(d2, 1e-4);
            if (radius > 0.0) attenuation *= 1.0 - smoothstep(0.8, 1.0, sqrt(d2) / radius);
        } else {
            if (radius <= 0.0) return false;
            attenuation = 1.0 - d2 / (radius * radius);
        }
        if (type == 3u) {
            float emissionCosine = dot(normalize(light.directionOuter.xyz), -L);
            emissionCosine = light.halfUpSides.w > 0.5 ? abs(emissionCosine) : max(emissionCosine, 0.0);
            attenuation *= emissionCosine * light.halfRightArea.w / float(rectSampleCount);
        }
        if (type == 2u) {
            if (dot(light.directionOuter.xyz, light.directionOuter.xyz) < 1e-12) return false;
            float cosine = dot(normalize(light.directionOuter.xyz), -L);
            float inner = light.coneBias.x;
            float outer = light.directionOuter.w;
            attenuation *= inner == outer ? step(outer, cosine) : smoothstep(outer, inner, cosine);
        }
    }
    if (attenuation <= 0.0 || dot(normal, L) <= 0.0 || light.colorIntensity.w <= 0.0)
        return false;
    if (light.identity.z != 0u) {
        bool ready = worldLights.header.z == 1u;
        int visibility = -1;
#ifdef PRIMAL_WORLD_SHADOW_ATLAS
        if (type == 0u && ready) visibility = worldSunVisibility(index, light, world, normal);
        if ((type == 1u || type == 2u) && ready && worldLights.header.w > 0u)
            visibility = worldAtlasVisibility(index, light, world, normal);
#endif
        if (visibility < 0) {
            visibility = type == 0u
                ? analyticDirectionalVisibility(world, normal, L, light.coneBias.y, ready)
                : analyticLocalVisibility(world, normal, source, light.coneBias.y, ready);
        }
        if (visibility != 1) return false;
    }
    incoming = light.colorIntensity.rgb * (light.colorIntensity.w * attenuation);
    return true;
}
