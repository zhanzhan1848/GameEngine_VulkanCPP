#pragma once

#include "Fluid/GasSolver.h"

#include <cstdint>
#include <string>
#include <vector>

namespace primal::fluid {

// Dense, world-space scalar/vector field for a deterministic volumetric VFX
// puff. Coordinates use metres with +Y up. Samples are stored X-fastest.
class SmokeVolumeField {
public:
    enum class Style : std::uint8_t {
        Mushroom,
        TrailBurst,
        ClusterBloom
    };

    struct Config {
        Vec3 originMeters{-2.7f, -0.45f, -2.7f};
        Vec3 extentMeters{5.4f, 8.4f, 5.4f};
        std::uint32_t resolutionX{108};
        std::uint32_t resolutionY{168};
        std::uint32_t resolutionZ{108};
        std::uint32_t seed{0x51A0E123u};
        // Enables compact ignition and occupied-region transport intended for
        // the desktop/high-detail presentation. Standard bridge presets can
        // keep the legacy field evolution by setting this false.
        bool highFidelity{true};
        Style style{Style::Mushroom};
    };

    struct Snapshot {
        Vec3 originMeters{};
        Vec3 extentMeters{};
        std::uint32_t resolutionX{};
        std::uint32_t resolutionY{};
        std::uint32_t resolutionZ{};
        std::vector<float> densityKgPerM3;
        // Mass redistributed within resolved folds, used by rendering and scalar-grid export.
        // The raw transport field is kept separately for the following simulation step.
        std::vector<float> foldedDensityKgPerM3;
        const std::vector<float>& opticalDensity() const noexcept {
            return foldedDensityKgPerM3.empty() ? densityKgPerM3 : foldedDensityKgPerM3;
        }
        std::vector<float> temperatureKelvin;
        std::vector<Vec3> velocityMetersPerSecond;
        // Offset from the cell's current world position to its transported
        // smoke-detail coordinate. Renderers sample detail at position + offset.
        std::vector<Vec3> materialOffsetMeters;
        double timeSeconds{};
    };

    bool Initialize(const Config& config, std::string& error);

    // Consume elapsed game time using a deterministic 30 Hz field clock.
    // A delayed frame may perform several steps, but is limited to 0.25 s.
    bool Advance(double elapsedSeconds, std::string& error);

    const Snapshot& snapshot() const noexcept { return current_; }
    std::uint64_t generation() const noexcept { return generation_; }
    bool initialized() const noexcept { return initialized_; }
    void Reset() noexcept;

private:
    bool SeedExplosion(std::string& error);
    bool Step(float dt, std::string& error);

    float SampleDensity(Vec3 position) const noexcept;
    float SampleTemperature(Vec3 position) const noexcept;
    Vec3 SampleVelocity(Vec3 position) const noexcept;
    std::size_t Index(std::uint32_t x, std::uint32_t y, std::uint32_t z) const noexcept;

    Config config_{};
    Snapshot current_{};
    Snapshot next_{};
    struct FoldParcel {
        Vec3 position;
        Vec3 tangentPoint;
        float birthSeconds;
        float seedDensity;
    };
    std::vector<FoldParcel> folds_;
    void AdvanceFolds(float dt, float crownHeight, float crownRadius);
    double accumulatorSeconds_{};
    std::uint64_t generation_{};
    bool initialized_{};
};

} // namespace primal::fluid
