#pragma once

#include <cstdint>

namespace primal::graphics::rhi::p2_upload {

// P2.0 feature switches. Requested via env; effective stays false until the
// corresponding milestone lands (G: P2.1/P2.2, U: P2.3). Independent rollback.
struct FeatureState {
    bool gRequested{};
    bool gEffective{};
    bool uRequested{};
    bool uEffective{};
    bool denseStream{};
    std::uint32_t denseStreamInterval{45};
};

FeatureState QueryFeatures();
// Logs one line: [P2Upload] g_requested=.. g_effective=.. u_requested=.. u_effective=.. dense=..
void LogFeatureState(const FeatureState& state);

} // namespace primal::graphics::rhi::p2_upload
