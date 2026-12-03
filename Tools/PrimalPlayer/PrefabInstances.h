#pragma once

#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <iomanip>
#include <limits>
#include <locale>
#include <sstream>
#include <string>
#include <unordered_set>
#include <vector>

struct PrefabInstance {
    std::string id;
    std::string prefab;
    std::array<float, 3> offset{};
};

// Per-scene state. Only the live set is reconstructed. The sequence survives
// deletions so that a saved reference can never bind to a replacement.
struct PrefabInstances {
    std::uint64_t next = 1;
    std::vector<PrefabInstance> live;

    std::string reserveId(const std::string& sceneId)
    {
        if (sceneId.empty() || !next || next == std::numeric_limits<std::uint64_t>::max()) return {};
        return sceneId + ":" + std::to_string(next++);
    }

    std::string serialize() const
    {
        std::ostringstream out;
        out.imbue(std::locale::classic());
        out << "prefabs-v1 " << next << ' ' << live.size() << '\n'
            << std::setprecision(std::numeric_limits<float>::max_digits10);
        for (const auto& item : live)
            out << std::quoted(item.id) << ' ' << std::quoted(item.prefab) << ' '
                << item.offset[0] << ' ' << item.offset[1] << ' ' << item.offset[2] << '\n';
        return out.str();
    }

    bool parse(const std::string& text, std::string& error)
    {
        // World saves produced before dynamic instances leave this field empty.
        if (text.empty()) { *this = {}; return true; }
        std::istringstream input(text);
        input.imbue(std::locale::classic());
        std::string version;
        PrefabInstances candidate;
        size_t count = 0;
        if (!(input >> version >> candidate.next >> count) || version != "prefabs-v1" ||
            !candidate.next || count > text.size()) {
            error = "invalid prefab save header";
            return false;
        }
        std::unordered_set<std::string> ids;
        for (size_t i = 0; i < count; ++i) {
            PrefabInstance item;
            if (!(input >> std::quoted(item.id) >> std::quoted(item.prefab) >>
                  item.offset[0] >> item.offset[1] >> item.offset[2]) ||
                item.prefab.empty() || !ids.insert(item.id).second ||
                !std::all_of(item.offset.begin(), item.offset.end(), [](float v){ return std::isfinite(v); })) {
                error = "invalid or duplicate prefab instance in save";
                return false;
            }
            const auto colon = item.id.rfind(':');
            std::uint64_t serial = 0;
            if (colon != std::string::npos && colon != 0) {
                const auto end = item.id.data() + item.id.size();
                const auto r = std::from_chars(item.id.data() + colon + 1, end, serial);
                if (r.ec != std::errc{} || r.ptr != end) serial = 0;
            }
            if (!serial || serial >= candidate.next) {
                error = "invalid prefab instance serial in save";
                return false;
            }
            candidate.live.push_back(std::move(item));
        }
        if (!(input >> std::ws).eof()) { error = "trailing prefab save data"; return false; }
        *this = std::move(candidate);
        return true;
    }
};
