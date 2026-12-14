#include "P2UploadFeatures.h"

#include "Engine/Common/CoreLogStream.h"

#include <cstdlib>
#include <cstring>

namespace primal::graphics::rhi::p2_upload {
namespace {

bool EnvTruthy(const char* name) {
    const char* v = std::getenv(name);
    return v && v[0] && std::strcmp(v, "0") != 0;
}

std::uint32_t EnvU32(const char* name, std::uint32_t fallback) {
    const char* v = std::getenv(name);
    if (!v || !v[0]) return fallback;
    char* end = nullptr;
    const unsigned long parsed = std::strtoul(v, &end, 10);
    if (!end || end == v || *end != '\0' || parsed == 0 || parsed > 10000ul) return fallback;
    return static_cast<std::uint32_t>(parsed);
}

} // namespace

FeatureState QueryFeatures() {
    FeatureState state{};
    state.gRequested = EnvTruthy("PRIMAL_P2_GEOMETRY_BATCH");
    state.uRequested = EnvTruthy("PRIMAL_P2_DYNAMIC_UBO");
    state.denseStream = EnvTruthy("PRIMAL_P2_DENSE_STREAM");
    state.denseStreamInterval = EnvU32("PRIMAL_P2_DENSE_STREAM_INTERVAL", 45);
    // P2.0: infrastructure not yet wired — effective remains false.
    state.gEffective = false;
    state.uEffective = false;
    return state;
}

void LogFeatureState(const FeatureState& state) {
    PRIMAL_LOG_STREAM(Info, "RHI")
        << "[P2Upload] g_requested=" << int(state.gRequested)
        << " g_effective=" << int(state.gEffective)
        << " u_requested=" << int(state.uRequested)
        << " u_effective=" << int(state.uEffective)
        << " dense=" << int(state.denseStream)
        << " interval=" << state.denseStreamInterval
        << std::endl;
}

} // namespace primal::graphics::rhi::p2_upload
