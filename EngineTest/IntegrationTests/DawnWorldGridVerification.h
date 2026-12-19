#pragma once
#include "DawnSponzaWorldLights.h"

namespace primal::tests::dawn_sponza {

// Native and browser mode 12 share the same v1 parser, light IDs and camera.
// Reset the bounce phase between paths so the comparison uses the same rays.
template<class Render>
bool VerifyDawnWorldGrid(WorldLightsPipeline& pipeline, DawnDevice& device, Render render, std::ostringstream& out) {
    using Path = DawnWorldGrid::Path;
    std::vector<RenderLight> lights;
    auto parse = [&](const std::string& text) {
        std::istringstream input(text);
        return ReadWorldLightFile(input, lights);
    };
    const std::string header = "world-lights-v1\n";
    const u32 marker = id::new_generation(7002);
    // Only the high-generation point contributes. A second, dark local point
    // overflows capacity one, while the distant points must be culled.
    const std::string key = std::to_string(marker) + " 1 1 1.8 -.25 0 0 1 1 .6 .3 80 4 1 0 0\n";
    std::string rows = "8000 1 1 1 -.25 0 0 1 0 0 0 0 4 1 0 0\n";
    rows += "8001 0 0 0 0 0 -1 0 0 0 0 0 0 1 0 0\n";
    std::string fixture;
    for (u32 i = 2; i < kWorldLightCapacity; ++i) {
        rows += std::to_string(8000 + i) + " 1 32 0 1 0 0 1 0 0 0 0 .6 1 0 0\n";
        if (i == 63) fixture = header + key + rows;
    }
    const bool rejected = parse("") == LightFileStatus::Invalid &&
        parse(header + "1 2") == LightFileStatus::Invalid &&
        parse(header + rows + key) == LightFileStatus::Unsupported;
    out << "{\"invalidInputsRejected\":" << (rejected ? "true" : "false");
    bool ok = rejected && parse(header) == LightFileStatus::Loaded && lights.empty() &&
              pipeline.SetLights(lights, 1.f);
    auto measure = [&](Path path, const char* name) {
        pipeline.grid.path = path;
        pipeline.grid.ObserveNext();
        pipeline.InvalidateBounceHistory();
        const auto result = render();
        out << ",\"" << name << "\":{\"routes\":";
        ok &= pipeline.grid.Read(device, out);
        const auto& d = result.direct;
        const auto& b = result.indirectRadiance;
        out << ",\"direct\":[" << d[0] << ',' << d[1] << ',' << d[2]
            << "],\"indirect\":[" << b[0] << ',' << b[1] << ',' << b[2] << "]}";
        return result;
    };
    const auto dark = measure(Path::Full, "empty");
    ok &= dark.direct[0] == 0.f && dark.indirectRadiance[0] == 0.f;
    ok &= parse(fixture) == LightFileStatus::Loaded && lights.size() == 65 &&
          lights.back().entityId == marker && pipeline.SetLights(lights, 1.f);
    const auto full = measure(Path::Full, "full");
    ok &= full.direct[0] > 0.f;
    float error = 0.f;
    auto compare = [&](Path path, const char* name) {
        const auto sample = measure(path, name);
        for (int i = 0; i < 3; ++i) {
            const float delta = std::abs(sample.direct[i] - full.direct[i]) / std::max(.001f, std::abs(full.direct[i]));
            ok &= std::isfinite(delta) && std::isfinite(sample.indirectRadiance[i]);
            error = std::max(error, delta);
        }
    };
    compare(Path::Indexed, "grid");
    compare(Path::Truncated, "truncated");
    compare(Path::Overflow, "overflow");
    pipeline.grid.path = Path::Indexed;
    ok &= error <= 1e-4f;
    out << ",\"maxDirectRelative\":" << error << ",\"passed\":" << (ok ? "true" : "false") << "}";
    return ok;
}
} // namespace primal::tests::dawn_sponza
