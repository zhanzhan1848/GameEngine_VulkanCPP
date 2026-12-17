#pragma once

#include <cstdint>

// Read-only logical state at a committed step. Count is the number of
// particles/bodies, or cells for a volume. The first position/velocity is
// reported for particle and rigid-body cases. Units are SI.
struct alignas(8) FluidClockSample {
    double seconds;
    std::uint64_t state_hash;
    std::uint32_t count;
    float position[3];
    float velocity[3];
};
static_assert(sizeof(FluidClockSample) == 48);
