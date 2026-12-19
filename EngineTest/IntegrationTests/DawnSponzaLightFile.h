#pragma once

#include "Graphics/RenderScene.h"
#include <algorithm>
#include <cmath>
#include <numbers>
#include <sstream>
#include <string>
#include <vector>

namespace primal::tests::dawn_sponza {

inline constexpr u32 kWorldLightCapacity = 256;

// Legacy Dawn files use names, angles in degrees, and IDs assigned in file order.
inline bool ReadNamedLight(std::istringstream& ss, const std::string& kind, graphics::RenderLight& l) {
    using graphics::LightType;
    l.shadowBias = 0.002f;
    if (kind == "dir" || kind == "directional") {
        l.type = LightType::Directional;
        int shadow = 1, photo = 1;
        float dx, dy, dz, r, g, b;
        if (!(ss >> dx >> dy >> dz >> r >> g >> b >> l.intensity)) return false;
        l.direction = {dx, dy, dz};
        l.color = {r, g, b};
        if (ss >> shadow) l.castShadow = (shadow != 0);
        if (ss >> photo) l.photometric = (photo != 0);
    } else if (kind == "point") {
        l.type = LightType::Point;
        int shadow = 1, photo = 1;
        float px, py, pz, r, g, b;
        if (!(ss >> px >> py >> pz >> r >> g >> b >> l.intensity >> l.range)) return false;
        l.position = {px, py, pz};
        l.color = {r, g, b};
        if (ss >> shadow) l.castShadow = (shadow != 0);
        if (ss >> photo) l.photometric = (photo != 0);
    } else if (kind == "spot") {
        l.type = LightType::Spot;
        float innerDeg = 20.f, outerDeg = 35.f;
        int shadow = 1, photo = 1;
        float px, py, pz, dx, dy, dz, r, g, b;
        if (!(ss >> px >> py >> pz >> dx >> dy >> dz >> r >> g >> b >> l.intensity >> l.range
                 >> innerDeg >> outerDeg)) return false;
        l.position = {px, py, pz};
        l.direction = {dx, dy, dz};
        l.color = {r, g, b};
        l.innerCone = std::cos(innerDeg * float(std::numbers::pi / 180.0));
        l.outerCone = std::cos(outerDeg * float(std::numbers::pi / 180.0));
        if (ss >> shadow) l.castShadow = (shadow != 0);
        if (ss >> photo) l.photometric = (photo != 0);
    } else if (kind == "rect" || kind == "area") {
        l.type = LightType::Area;
        int shadow = 1, nits = 0, twoSided = 0;
        float px, py, pz, dx, dy, dz, rx, ry, rz, r, g, b;
        if (!(ss >> px >> py >> pz >> dx >> dy >> dz >> rx >> ry >> rz
                 >> l.widthMeters >> l.heightMeters >> r >> g >> b >> l.intensity >> l.range)) return false;
        l.position = {px, py, pz};
        l.direction = {dx, dy, dz};
        l.rectangleRight = {rx, ry, rz};
        l.color = {r, g, b};
        if (ss >> shadow) l.castShadow = (shadow != 0);
        if (ss >> nits) l.luminanceNits = (nits != 0);
        if (ss >> twoSided) l.twoSided = (twoSided != 0);
    } else {
        return false;
    }
    return true;
}

// A v1 header alone means zero analytic lights. An unreadable or malformed
// explicit file must never silently select the five-light demo preset.
enum class LightFileStatus { Loaded, Invalid, Unsupported };

inline LightFileStatus ReadWorldLightFile(std::istream& in, std::vector<graphics::RenderLight>& result) {
    using graphics::RenderLight;
    std::vector<RenderLight> lights;
    std::string line;
    bool v1 = false;
    while (std::getline(in, line)) {
        if (!v1 && lights.empty() && line == "world-lights-v1") {
            v1 = true;
            continue;
        }
        RenderLight light{};
        light.photometric = true;
        if (v1) {
            std::istringstream row(line);
            u64 uid;
            u32 type, shadow;
            float x, y, z, dx, dy, dz, r, g, b;
            if (!(row >> uid >> type >> x >> y >> z >> dx >> dy >> dz >> r >> g >> b
                      >> light.intensity >> light.range >> light.innerCone >> light.outerCone >> shadow) ||
                uid >= id::invalid_id || type > 3 || shadow > 1) return LightFileStatus::Invalid;
            if (type == 3) return LightFileStatus::Unsupported; // P4.0 numeric fixtures cover points and spots.
            std::string extra;
            if (row >> extra) return LightFileStatus::Invalid;
            light.entityId = static_cast<u32>(uid);
            light.type = static_cast<graphics::LightType>(type);
            light.position = {x, y, z};
            light.direction = {dx, dy, dz};
            light.color = {r, g, b};
            light.castShadow = shadow != 0;
        } else {
            std::istringstream row(line.substr(0, line.find('#')));
            std::string kind;
            if (!(row >> kind)) continue;
            light.entityId = 1001 + static_cast<u32>(lights.size());
            if (!ReadNamedLight(row, kind, light)) return LightFileStatus::Invalid;
        }
        if (lights.size() == kWorldLightCapacity) return LightFileStatus::Unsupported;
        lights.push_back(light);
    }
    if (!in.eof() || (!v1 && lights.empty())) return LightFileStatus::Invalid;
    if (v1) {
        std::sort(lights.begin(), lights.end(), [](const auto& a, const auto& b) { return a.entityId < b.entityId; });
        for (size_t i = 1; i < lights.size(); ++i)
            if (lights[i-1].entityId == lights[i].entityId) return LightFileStatus::Invalid;
    }
    result = std::move(lights);
    return LightFileStatus::Loaded;
}

} // namespace primal::tests::dawn_sponza
