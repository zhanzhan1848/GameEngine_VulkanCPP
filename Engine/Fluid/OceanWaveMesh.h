#pragma once

#include "Engine/Fluid/LiquidSurfaceMesh.h"
#include "Engine/Fluid/OceanSurface.h"

#include <cstdint>
#include <span>
#include <string>
#include <vector>

namespace primal::fluid {

// Broad open-water patch sampled in metres. The default 24 m by 18 m footprint
// uses a 0.28 m grid, which stays inexpensive in both native and WebAssembly builds.
struct OceanWaveMeshConfig {
    float widthMeters{24.0f};
    float lengthMeters{18.0f};
    float sampleSpacingMeters{0.28f};
    float waterDepthMeters{24.0f};
    float flowXMetersPerSecond{0.15f};
    float flowZMetersPerSecond{0.0f};
    std::uint32_t maximumVertices{65536};
};

// An authored reference spectrum with broad swells and shorter crossing chop.
inline constexpr std::array<OceanWave, 8> kOceanReferenceWaves{{
    {9.0f, 0.48f, 1.0f, 0.26f, 0.62f, 0.12f},
    {5.2f, 0.24f, 0.48f, 1.0f, 0.50f, 1.37f},
    {3.1f, 0.14f, -0.68f, 0.74f, 0.40f, 2.51f},
    {2.0f, 0.075f, 0.95f, -0.32f, 0.32f, 0.87f},
    {1.28f, 0.040f, 0.22f, 1.0f, 0.24f, 4.08f},
    {7.1f, 0.27f, -0.84f, 0.54f, 0.46f, 3.14f},
    {2.55f, 0.095f, 0.73f, 0.68f, 0.33f, 5.20f},
    {1.65f, 0.052f, -0.35f, 0.94f, 0.25f, 1.91f}
}};

// Owns a stable index topology. Configure allocates vertices and indices once,
// then Update refreshes only vertex data and actual deformed bounds. Double
// buffering preserves the last valid mesh if a spectrum update fails.
class OceanWaveMesh {
public:
    bool Configure(const OceanWaveMeshConfig& config, std::string& error);
    bool Update(std::span<const OceanWave> waves, double seconds,
                std::string& error, const OceanFlowMap* flowMap = nullptr);

    const LiquidSurfaceMeshData& data() const { return mesh_; }
    const OceanWaveMeshConfig& config() const { return config_; }
    bool configured() const { return configured_; }

private:
    OceanWaveMeshConfig config_{};
    LiquidSurfaceMeshData mesh_;
    std::vector<LiquidSurfaceVertex> nextVertices_;
    std::uint32_t columns_{};
    std::uint32_t rows_{};
    float stepX_{};
    float stepZ_{};
    bool configured_{};
};

} // namespace primal::fluid
