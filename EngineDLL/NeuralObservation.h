#pragma once

#include <cstdint>

struct NeuralRigidObservationV1 {
    std::uint64_t body;
    std::uint64_t completed_step;
    double seconds;
    float position_m[3];
    std::uint32_t reserved;
};
static_assert(sizeof(NeuralRigidObservationV1) == 40);

struct NeuralFluidObservationV1 {
    std::uint64_t generation;
    std::uint64_t completed_step;
    std::uint64_t topology;
    double seconds;
    std::uint32_t kind; // 1 = liquid top in metres, 2 = eight smoke densities in kg/m³
    std::uint32_t gpu;
    float values[8];
};
static_assert(sizeof(NeuralFluidObservationV1) == 72);
