#pragma once

#include "Graphics/Scene/RenderSceneSnapshot.h"
#include "Graphics/Scene/WorldLightSnapshot.h"
#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <limits>
#include <vector>

namespace primal::graphics {

// Flattened std430 words shared with WorldLightGrid.glsl. Off-grid receivers
// and overflowing cells use the complete light snapshot, in submission order.
inline std::vector<u32> BuildWorldLightGrid(const RenderSceneSnapshot& scene,
                                            std::span<const WorldLightRecord> lights, u32 capacity) {
    constexpr u32 side = 8;
    constexpr u32 cellCount = side * side * side;
    constexpr u32 headerWords = 20;
    std::vector<u32> words(headerWords + 2 * cellCount);
    if (scene.GetInstanceData().empty()) return {};

    const float infinity = std::numeric_limits<float>::infinity();
    std::array<float,3> low{infinity, infinity, infinity};
    std::array<float,3> high{-infinity, -infinity, -infinity};
    for (const auto& instance : scene.GetInstanceData()) {
        const float centre[]{instance.bounds_center.x, instance.bounds_center.y, instance.bounds_center.z};
        const float radius = instance.bounds_radius;
        if (!std::isfinite(radius) || radius < 0) return {};
        for (u32 axis = 0; axis < 3; ++axis) {
            if (!std::isfinite(centre[axis])) return {};
            low[axis] = std::min(low[axis], centre[axis] - radius);
            high[axis] = std::max(high[axis], centre[axis] + radius);
        }
    }
    words[0] = 0x574c4731u;
    words[1] = side;
    words[2] = capacity;
    words[3] = u32(lights.size());
    float step[3];
    for (u32 axis = 0; axis < 3; ++axis) {
        // Include receiver bias, boundary rounding and flat geometry.
        low[axis] -= .01f;
        high[axis] += .01f;
        step[axis] = (high[axis] - low[axis]) / side;
        if (!std::isfinite(step[axis]) || step[axis] <= 0) return {};
        words[4+axis] = std::bit_cast<u32>(low[axis]);
        words[8+axis] = std::bit_cast<u32>(1.f / step[axis]);
    }

    for (u32 cell = 0; cell < cellCount; ++cell) {
        const u32 coordinate[]{cell % side, (cell / side) % side, cell / (side * side)};
        float cellLow[3], cellHigh[3];
        for (u32 axis = 0; axis < 3; ++axis) {
            cellLow[axis] = low[axis] + coordinate[axis] * step[axis] - .001f;
            cellHigh[axis] = low[axis] + (coordinate[axis]+1) * step[axis] + .001f;
        }
        const u32 start = u32(words.size());
        for (u32 i = 0; i < lights.size(); ++i) {
            const auto& light = lights[i];
            float radius = light.position_range.w;
            if (light.identity[1] != 0u && radius > 0) {
                // Rectangle range applies around each sampled emitter point.
                if (light.identity[1] == 3u) {
                    const auto length = [](const math::v4& v) { return std::sqrt(v.x*v.x + v.y*v.y + v.z*v.z); };
                    radius += length(light.half_right_area) + length(light.half_up_sides);
                }
                const float centre[]{light.position_range.x, light.position_range.y, light.position_range.z};
                float distanceSquared = 0;
                for (u32 axis = 0; axis < 3; ++axis) {
                    const float distance = std::max({cellLow[axis] - centre[axis], 0.f, centre[axis] - cellHigh[axis]});
                    distanceSquared += distance * distance;
                }
                if (distanceSquared > radius * radius) continue;
            }
            words.push_back(i);
            if (words.size() - start > capacity) break;
        }
        const u32 count = u32(words.size()) - start;
        words[headerWords + 2*cell] = start;
        if (count > capacity) {
            words.resize(start);
            words[headerWords + 2*cell + 1] = ~u32(0);
            ++words[11]; // Overflow cells.
        } else {
            words[headerWords + 2*cell + 1] = count;
            words[12] = std::max(words[12], count);
        }
    }
    words[13] = u32(words.size()) - headerWords - cellCount*2;
    return words;
}

} // namespace primal::graphics
