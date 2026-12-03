#pragma once

#include "Graphics/RenderScene.h"
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <span>

namespace primal::graphics {

// std430 mirrors WorldLights.glsl. identity[0] preserves the complete ECS
// entity ID (including generation), never the compact index in this array.
struct alignas(16) WorldLightRecord {
    math::v4 position_range;
    math::v4 color_intensity;
    math::v4 direction_outer;
    math::v4 cone_bias;
    u32 identity[4]; // entity, type (directional/point/spot), casts shadow, physical units
};
static_assert(sizeof(WorldLightRecord) == 80 && alignof(WorldLightRecord) == 16);
static_assert(offsetof(WorldLightRecord, color_intensity) == 16);
static_assert(offsetof(WorldLightRecord, direction_outer) == 32);
static_assert(offsetof(WorldLightRecord, cone_bias) == 48);
static_assert(offsetof(WorldLightRecord, identity) == 64);

inline std::vector<WorldLightRecord> PackWorldLights(std::span<const RenderLight> lights,
                                                      float legacyScale) {
    std::vector<WorldLightRecord> packed;
    packed.reserve(lights.size());
    for (const auto& light : lights) {
        const auto finite = [](math::v3 v) {
            return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
        };
        if (!finite(light.color) || !finite(light.position) || !finite(light.direction) ||
            !std::isfinite(light.intensity) || !std::isfinite(light.range) ||
            !std::isfinite(light.innerCone) || !std::isfinite(light.outerCone) ||
            !std::isfinite(light.shadowBias)) continue;
        u32 type;
        switch (light.type) {
        case LightType::Directional: type = 0; break;
        case LightType::Point: type = 1; break;
        case LightType::Spot: type = 2; break;
        default: continue;
        }
        const float inner = std::clamp(light.innerCone, -1.f, 1.f);
        const float outer = std::clamp(light.outerCone, -1.f, inner);
        float intensity = std::max(0.f, light.intensity);
        if (!light.photometric) intensity *= legacyScale;
        else if (type == 1) intensity /= 4.f * 3.14159265f;
        else if (type == 2) {
            // Cosine-domain smoothstep integrates to half the transition band.
            const float solidAngle = 3.14159265f * ((1.f - inner) + (1.f - outer));
            intensity = solidAngle > 0.f ? intensity / solidAngle : 0.f;
        }
        if (!std::isfinite(intensity)) continue;
        packed.push_back({
            {light.position.x, light.position.y, light.position.z, light.range},
            {light.color.x, light.color.y, light.color.z, intensity},
            {light.direction.x, light.direction.y, light.direction.z, outer},
            {inner, std::max(0.f, light.shadowBias), 0.f, 0.f},
            {light.entityId, type, light.castShadow ? 1u : 0u, light.photometric ? 1u : 0u}
        });
    }
    return packed;
}

} // namespace primal::graphics
