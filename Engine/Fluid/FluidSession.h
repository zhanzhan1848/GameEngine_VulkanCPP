#pragma once

#include "Engine/Fluid/GasSolver.h"
#include "Engine/Fluid/LiquidSolver.h"
#include "Engine/Fluid/LiquidSurfaceMesh.h"
#include "Engine/Fluid/OceanSurface.h"
#include "Engine/Fluid/SmokeVolume.h"

#include <string>
#include <cstdint>
#include <memory>
#include <optional>
#include <vector>

namespace primal::graphics::rhi { class RHIDeviceBase; }
namespace primal::graphics::fluid { class FluidComputeSession; }

namespace primal::fluid {

enum class SessionPreset { smoke, pour, floating_sphere, ocean, points, grid, explosion };

struct SessionConfig {
    std::string id;
    SessionPreset preset{SessionPreset::smoke};
    float metersPerUnit{1.0f};
    float densityRatio{0.55f};
    float smokeExtinctionM2PerKg{8.0f};
    float smokeTimeScale{1.0f};
    float waterTimeScale{1.0f};
    float flowMetersPerSecond{0.15f};
    std::optional<OceanFlowMap> flowMap;
    float fps{30};
    std::string cachePath, fieldName, fieldUnit, upAxis{"Y"};
    bool obstacle{true};
    std::uint32_t smokeSeed{0x51A0E123u};
    float waterlineMeters{0.4f};
    float sphereRadiusMeters{0.15f};
    float liquidBasinHalfWidthMeters{1.0f};
    int liquidBlockSize{3}; // Number of samples along each edge of the initial water block.
    std::string liquidSeedLayout{"block"};
    float liquidParticleSpacingMeters{0.08f}; // SI spacing; the legacy default preserves old cases.
    float liquidInitialVelocityMetersPerSecond{0.7f};
    float liquidPoolRadiusMeters{0.48f};
    float liquidPoolDepthMeters{0.105f};
    float liquidDropRadiusMeters{0.14f};
    float liquidImpactSpeedMetersPerSecond{1.2f};
    LiquidSurfaceMeshConfig liquidSurfaceMesh{};
    std::string solverBackend{"cpu"};
    SmokeVolumeField::Style smokeStyle{SmokeVolumeField::Style::Mushroom};
};

struct SessionSnapshot {
    std::vector<Vec3> positions;
    std::vector<Vec3> velocities;
    // Present for rigid-body presets; Euler radians copied from that same
    // simulation body so rendering proxies can consume the complete pose.
    std::vector<Vec3> orientations;
    std::vector<float> densityKgPerM3;
    float totalMassKg{0.0f};
    float massErrorFraction{0.0f};
    float maxDensityError{0.0f};
    float submergedFraction{0.0f};
    double seconds{0.0};
    std::string solverBackend{"cpu"};
    std::string solverFallbackReason;
    std::string solverDeviceName;
    LiquidSurfaceMeshConfig liquidSurfaceMesh{};
};

// Parse the shared fluid-case schema. Cache-only presets can be parsed for the
// CLI importer but cannot be configured as native simulations.
bool ParseFluidSessionCase(const char* path, SessionConfig& config, std::string& error);

// Owns the native simulation state used by both primal-engine and PrimalPlayer.
// A floating-sphere session creates only its body; initializePhysicsWorld=true
// is reserved for the standalone CLI. A Player session borrows its already
// initialized Jolt world and never advances that world itself.
class FluidSession {
public:
    FluidSession();
    ~FluidSession();
    FluidSession(const FluidSession&) = delete;
    FluidSession& operator=(const FluidSession&) = delete;

    bool Configure(const SessionConfig& config, bool initializePhysicsWorld,
                   std::string& error, graphics::rhi::RHIDeviceBase* device = nullptr,
                   bool externalPhysicsClock = false);
    bool SetTimeScales(float smoke, float water, std::string& error);
    bool Advance(double elapsedSeconds, std::string& error);
    bool AdvanceFixedStep(std::string& error);
    bool Sample(SessionSnapshot& snapshot, std::string& error) const;
    void Reset();

    SessionPreset preset() const { return config_.preset; }
    const SmokeVolumeField::Snapshot* smokeVolume() const noexcept {
        return config_.preset == SessionPreset::explosion && smokeVolume_.initialized()
            ? &smokeVolume_.snapshot() : nullptr;
    }
    std::uint64_t smokeVolumeGeneration() const noexcept { return smokeVolume_.generation(); }
    float smokeExtinctionM2PerKg() const { return config_.smokeExtinctionM2PerKg; }
    bool configured() const { return configured_; }
    double seconds() const { return elapsedSeconds_; }
    double simulationSeconds() const;
    float liquidBasinHalfWidthMeters() const { return config_.liquidBasinHalfWidthMeters; }
    float liquidPreviewHeightMeters() const {
        if (config_.liquidSeedLayout == "drop-impact")
            return config_.liquidPoolDepthMeters + 2.0f * config_.liquidDropRadiusMeters + 0.72f;
        return 0.85f + float(config_.liquidBlockSize - 1) * config_.liquidParticleSpacingMeters;
    }
    const std::vector<Particle>& liquidParticles() const { return liquid_.particles(); }
    static constexpr double FixedTimeStepSeconds() { return 1.0 / 120.0; }

private:
    bool AdvanceGasStep(std::string& error);
    bool AdvanceLiquidStep(double simSeconds, std::string& error);
    bool AdvanceHostTicks(unsigned hostTicks, std::string& error, unsigned& completedTicks);

    SessionConfig config_{};
    GasSolver gas_;
    LiquidSolver liquid_;
    SmokeVolumeField smokeVolume_;
    std::unique_ptr<graphics::fluid::FluidComputeSession> gpuComputeSession_;
    std::uint64_t sphereBody_{0};
    bool ownsPhysicsWorld_{false};
    bool physicsExternallyStepped_{false};
    bool configured_{false};
    double elapsedSeconds_{0.0};
    double accumulator_{0.0};
    double domainAccumulatorSeconds_{0.0};
    double domainSimulationSeconds_{0.0};
    mutable std::uint64_t smokeMassGeneration_{0};
    mutable float smokeMassKg_{0.0f};
    float initialMassKg_{0.0f};
    graphics::rhi::RHIDeviceBase* gpuDevice_{nullptr};
    bool gpuBackendActive_{false};
    bool gpuStepSucceeded_{false};
    std::string solverFallbackReason_;
    std::string solverDeviceName_;
    std::vector<SphereObstacle> liquidObstacles_;
};

} // namespace primal::fluid
