#pragma once

#include "Engine/Fluid/CoupledWaterSphere.h"
#include "Engine/Fluid/OceanSurface.h"
#include "Graphics/RHI/Core/RHIDevice.h"

#include <array>
#include <memory>
#include <span>
#include <string>
#include <vector>

namespace primal::graphics::fluid {

struct FluidExtrasReport {
    bool success{false};
    std::string deviceName;
    std::string detail;
};

// Owns the GPU resources for auxiliary fluid solvers. Each instance is tied to
// the first RHI device passed to it and must be destroyed before that device.
class FluidExtrasComputeSession {
public:
    FluidExtrasComputeSession();
    ~FluidExtrasComputeSession();
    FluidExtrasComputeSession(FluidExtrasComputeSession&&) noexcept;
    FluidExtrasComputeSession& operator=(FluidExtrasComputeSession&&) noexcept;
    FluidExtrasComputeSession(const FluidExtrasComputeSession&) = delete;
    FluidExtrasComputeSession& operator=(const FluidExtrasComputeSession&) = delete;

    FluidExtrasReport DispatchOceanGrid(
        rhi::RHIDeviceBase& device, float originX, float originZ,
        float stepX, float stepZ, std::uint32_t nx, std::uint32_t nz,
        std::span<const primal::fluid::OceanWave> waves, float depthMeters,
        float flowX, float flowZ, double seconds,
        const primal::fluid::OceanFlowMap* flowMap,
        std::vector<primal::fluid::OceanSample>& samples);

    FluidExtrasReport DispatchOceanSamples(
        rhi::RHIDeviceBase& device,
        std::span<const std::array<float, 2>> coordinates,
        std::span<const primal::fluid::OceanWave> waves, float depthMeters,
        float flowX, float flowZ, double seconds,
        const primal::fluid::OceanFlowMap* flowMap,
        std::vector<primal::fluid::OceanSample>& samples);

    FluidExtrasReport DispatchCoupledSphereStep(
        rhi::RHIDeviceBase& device,
        const primal::fluid::CoupledWaterSphereConfig& config,
        const primal::fluid::CoupledWaterSphereState& currentState,
        float initialWaterSurfaceYMeters,
        const std::vector<primal::fluid::Particle>& gpuSolvedWater,
        float deltaSeconds,
        std::vector<primal::fluid::Particle>& waterWithReaction,
        primal::fluid::CoupledWaterSphereState& nextState,
        const primal::fluid::CoupledWaterSphereState& previousState,
        const primal::fluid::Vec3& contactImpulseNewtonSeconds = {});

    void Reset();

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace primal::graphics::fluid
