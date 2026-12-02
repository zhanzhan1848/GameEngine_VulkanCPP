#include "Engine/Fluid/LiquidSolver.h"
#include "Graphics/Fluid/FluidCompute.h"
#include "FluidTestDevices.h"

#include <algorithm>
#include <cmath>
#include <cstdio>

using namespace primal::fluid;
using namespace primal::graphics::fluid;
using namespace primal::graphics::rhi;

namespace {

LiquidConfig fixture_config() {
    LiquidConfig config;
    config.bounds = {{-1.0f, 0.0f, -1.0f}, {1.0f, 2.0f, 1.0f}};
    config.restDensityKgPerM3 = 1000.0f;
    config.smoothingRadiusMeters = 0.22f;
    config.particleRadiusMeters = 0.05f;
    config.maximumStepSeconds = 1.0f / 120.0f;
    config.solverIterations = 4;
    config.collisionDamping = 0.08f;
    return config;
}

bool check_cpu_gpu_step(RHIDeviceBase& device) {
    const LiquidConfig config = fixture_config();
    const std::vector<SphereObstacle> obstacles = {{{0.25f, 0.65f, 0.0f}, 0.13f}};
    const std::vector<Particle> initial = {
        {{0.10f, 0.65f, 0.0f}, {0.0f, 0.0f, 0.0f}, 0.025f},
        {{0.30f, 0.65f, 0.0f}, {0.0f, 0.0f, 0.0f}, 0.025f},
        {{0.10f, 0.85f, 0.0f}, {0.0f, -0.02f, 0.0f}, 0.025f},
        {{0.30f, 0.85f, 0.0f}, {0.0f, -0.02f, 0.0f}, 0.025f}
    };
    std::vector<Particle> gpu_particles;
    const FluidComputeReport report = DispatchLiquidStep(device, config, obstacles, initial,
                                                        gpu_particles);
    if (report.status != FluidComputeStatus::success) {
        std::fprintf(stderr, "[FluidCompute] GPU PBF dispatch unavailable: %s\n",
                     report.detail.c_str());
        return false;
    }
    std::printf("[FluidCompute] PBF device: %s\n", report.device_name.c_str());

    LiquidSolver cpu;
    if (!cpu.Configure(config) || !cpu.SetObstacles(obstacles) ||
        !cpu.AddParticles(initial) || !cpu.Step(config.maximumStepSeconds) ||
        gpu_particles.size() != cpu.particles().size()) return false;
    float maximum_error = 0.0f;
    bool changed = false;
    for (std::size_t index = 0; index < gpu_particles.size(); ++index) {
        const Particle& actual = gpu_particles[index];
        const Particle& expected = cpu.particles()[index];
        for (std::size_t axis = 0; axis < 3; ++axis) {
            maximum_error = std::max(maximum_error,
                std::abs(actual.position[axis] - expected.position[axis]));
            maximum_error = std::max(maximum_error,
                std::abs(actual.velocity[axis] - expected.velocity[axis]));
            changed |= actual.position[axis] != initial[index].position[axis] ||
                       actual.velocity[axis] != initial[index].velocity[axis];
        }
        if (actual.massKg != initial[index].massKg) return false;
    }
    if (!changed || maximum_error > 5.0e-3f) {
        std::fprintf(stderr, "[FluidCompute] CPU/GPU PBF max error %.9g, changed=%d\n",
                     maximum_error, changed ? 1 : 0);
        return false;
    }

    std::vector<Particle> oversized(65, initial.front());
    if (DispatchLiquidStep(device, config, {}, oversized, gpu_particles).status !=
        FluidComputeStatus::unsupported_particle_count) return false;
    std::vector<SphereObstacle> too_many_obstacles(5, obstacles.front());
    if (DispatchLiquidStep(device, config, too_many_obstacles, initial, gpu_particles).status !=
        FluidComputeStatus::unsupported_obstacle_count) return false;

    std::printf("[FluidCompute] CPU/GPU PBF step PASS, max component error %.9g\n",
                maximum_error);
    return true;
}

} // namespace

int main() { return RunFluidDevices(check_cpu_gpu_step); }
