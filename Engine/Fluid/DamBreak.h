#pragma once

#include "Fluid/LiquidSolver.h"

#include <utility>

namespace primal::fluid {

// The gate is open at t=0. A stationary reservoir at the left end of the
// flume collapses under gravity and advances over the initially dry bed.
inline bool InitializeDamBreak(LiquidSolver& liquid) {
    constexpr float spacing = 0.09f;
    LiquidConfig config;
    config.bounds = {{-1.30f, 0.0f, -0.40f}, {1.30f, 1.50f, 0.40f}};
    config.particleRadiusMeters = spacing * 0.3125f;
    config.smoothingRadiusMeters = spacing * 2.0f;
    config.maximumStepSeconds = 1.0f / 120.0f;

    constexpr unsigned columns = 6, layers = 11, rows = 9;
    const float mass = config.restDensityKgPerM3 * spacing * spacing * spacing;
    std::vector<Particle> particles;
    particles.reserve(columns * layers * rows);
    for (unsigned y = 0; y < layers; ++y) {
        for (unsigned z = 0; z < rows; ++z) {
            for (unsigned x = 0; x < columns; ++x) {
                const Vec3 position{
                    config.bounds.minimum[0] + 0.5f * spacing + x * spacing,
                    (y + 0.5f) * spacing,
                    (float(z) - 0.5f * float(rows - 1)) * spacing
                };
                particles.push_back({position, {}, mass});
            }
        }
    }
    LiquidSolver candidate;
    if (!candidate.Configure(config) || !candidate.AddParticles(particles)) return false;
    liquid = std::move(candidate);
    return true;
}

} // namespace primal::fluid
