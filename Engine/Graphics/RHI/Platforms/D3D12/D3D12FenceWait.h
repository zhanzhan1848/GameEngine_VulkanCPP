#pragma once

#include <cstdint>

namespace primal::graphics::rhi::d3d12 {

// A timed-out registration can still wake the next wait on the same event.
// Only the fence value proves completion. UINT64_MAX signals device removal.
template<class ReadValue, class WaitEvent>
bool WaitForFenceTarget(std::uint64_t target, ReadValue readValue, WaitEvent waitEvent) {
    const auto before = readValue();
    if (before == UINT64_MAX || target == UINT64_MAX) return false;
    if (before >= target) return true;
    if (!waitEvent()) return false;
    const auto after = readValue();
    return after != UINT64_MAX && after >= target;
}

} // namespace primal::graphics::rhi::d3d12
