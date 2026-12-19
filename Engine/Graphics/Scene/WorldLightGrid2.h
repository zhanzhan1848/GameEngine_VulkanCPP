#pragma once

#include "Graphics/Scene/WorldLightSnapshot.h"
#include <algorithm>
#include <array>
#include <bit>
#include <bitset>
#include <cmath>
#include <limits>
#include <numeric>
#include <span>
#include <vector>

namespace primal::graphics {

// CPU reference and incremental builder. Input indices are those of the immutable,
// canonical WorldLightRecord snapshot, including its full entity generations.
// Each update publishes a complete word image and slices relative to baseVersion.
class WorldLightGrid2 {
public:
    using Point = std::array<float, 3>;
    struct Config {
        float firstCell = 1.f;
        u32 capacity = 32;
        bool operator==(const Config&) const = default;
    };
    struct WordRange { u32 offset, count; };
    struct Diagnostics {
        bool fullBuild = false;
        u32 rebuiltLayers = 0, updatedCells = 0, overflowCells = 0;
        u32 changedBytes = 0;
    };

    static constexpr u32 levels = 4, side = 16, cells = side * side * side;
    static constexpr u32 magic = 0x574c4732u, layout = 1, overflow = ~u32(0);
    // Header words 0..9: magic, layout, word count, light count, levels, side,
    // capacity, global offset and count, float firstCell. Then three little-endian
    // u64 values: table version, light snapshot, scene epoch. Four descriptors:
    // int3 origin_cell, float3 origin_metres, inverse width, directory, slots.
    static constexpr u32 descriptor = 16, layerWords = 9, header = descriptor + levels * layerWords;
    const std::vector<u32>& Words() const { return words; }
    std::vector<WordRange> changes;
    u64 version = 0, baseVersion = 0;
    Diagnostics stats;
    bool HasOnlyFiniteRadialLights() const { return finiteRadial_; }

    // A missed delta requires a full copy. A slot at the target needs no writes.
    std::span<const WordRange> RangesFor(u64 priorVersion) const {
        if (words.empty() || priorVersion == version) return {};
        if (priorVersion == baseVersion) return changes;
        return {&whole_, 1};
    }

    // Use a fresh builder for the full reference. Snapshot generation comes from
    // the main light table and also advances for radiometric-only changes.
    bool Update(std::span<const WorldLightRecord> lights, Point camera, u64 sceneEpoch,
                u64 snapshot, Config config = {1.f, 32}, bool canonicalSnapshot = false);
    std::vector<u32> Query(Point receiver) const;
    static bool Validate(std::span<const u32> table, u32 lightCount, u64 sceneEpoch,
                         u64 snapshot, u64 tableVersion);

private:
    using Cell = std::array<s32, 3>;
    using Dirty = std::bitset<cells>;
    struct Sphere {
        u32 uid;
        Point centre;
        double radius; // negative for global lights
        bool operator==(const Sphere&) const = default;
    };
    struct Layer {
        Cell origin;
        double width;
        u32 directory, slots;

        bool Contains(Cell c) const {
            for (u32 a = 0; a < 3; ++a)
                if (c[a] < origin[a] || c[a] >= origin[a] + s32(side)) return false;
            return true;
        }
        Cell WorldCell(u32 slot) const {
            Cell c = origin;
            for (auto& axis : c) {
                axis += s32((slot - u32(axis)) & (side - 1));
                slot /= side;
            }
            return c;
        }
    };

    std::vector<u32> words;
    Config config_{};
    u64 epoch_ = 0, snapshot_ = 0;
    std::array<Layer, levels> layers_{};
    std::vector<Sphere> previous_;
    std::vector<Sphere> current_;
    WordRange whole_{};
    u32 lightCount_ = 0;
    bool finiteRadial_ = false;

    static bool Finite(float v) {
        // Preserve NaN/Inf rejection in the engine's fast-math builds.
        const volatile u32 bits = std::bit_cast<u32>(v);
        return (bits & 0x7f800000u) != 0x7f800000u;
    }
    static bool ValidConfig(Config c) {
        return c.capacity && c.capacity <= 256 && Finite(c.firstCell) &&
               c.firstCell >= std::numeric_limits<float>::min() &&
               c.firstCell <= std::numeric_limits<float>::max() / (1u << (levels - 1));
    }
    static u32 Slot(Cell c) {
        return (u32(c[0]) & 15u) | ((u32(c[1]) & 15u) << 4) | ((u32(c[2]) & 15u) << 8);
    }
    static u32 Tag(Cell c) {
        return u32(c[0]) * 73856093u ^ u32(c[1]) * 19349663u ^ u32(c[2]) * 83492791u;
    }
    static u32 Directory(u32 level, u32 capacity) {
        return header + level * cells * (2 + capacity);
    }
    static bool Bounds(const WorldLightRecord& light, Sphere& s);
    template<class Visit> static void Intersections(const Sphere& s, const Layer& layer, Visit visit);
    void RebuildCells(const Layer& layer, const Dirty& dirty);
    void AddRange(u32 offset, u32 count) {
        if (!count) return;
        stats.changedBytes += count * sizeof(u32);
        if (!changes.empty() && changes.back().offset + changes.back().count == offset)
            changes.back().count += count;
        else
            changes.push_back({offset, count});
    }
};

inline bool WorldLightGrid2::Bounds(const WorldLightRecord& light, Sphere& s) {
    const auto& p = light.position_range;
    s = {light.identity[0], {}, -1.};
    if (!Finite(p.w)) return false;
    if (!light.identity[1] || p.w <= 0.f) return true;
    if (!Finite(p.x) || !Finite(p.y) || !Finite(p.z)) return false;
    double r = p.w;
    if (light.identity[1] == 3u) {
        for (const auto& axis : {light.half_right_area, light.half_up_sides}) {
            if (!Finite(axis.x) || !Finite(axis.y) || !Finite(axis.z)) return false;
            const double length = std::sqrt(double(axis.x)*axis.x + double(axis.y)*axis.y + double(axis.z)*axis.z);
            if (length > std::numeric_limits<float>::max() - r) return true;
            r += length;
        }
    }
    s.centre = {p.x, p.y, p.z};
    s.radius = r;
    return true;
}

// Clip before integer conversion. Padding depends only on the light and width,
// so moving the clip volume cannot change membership in an overlapping cell.
template<class Visit>
void WorldLightGrid2::Intersections(const Sphere& s, const Layer& layer, Visit visit) {
    if (s.radius < 0) return;
    const double scale = std::max({layer.width, s.radius, std::abs(double(s.centre[0])),
                                  std::abs(double(s.centre[1])), std::abs(double(s.centre[2]))});
    const double r = s.radius + 8 * std::numeric_limits<float>::epsilon() * scale;
    Cell lo, hi;
    for (u32 a = 0; a < 3; ++a) {
        const double first = std::max(double(layer.origin[a]), std::floor((s.centre[a] - r) / layer.width));
        const double last = std::min(double(layer.origin[a] + s32(side) - 1), std::floor((s.centre[a] + r) / layer.width));
        if (first > last) return;
        lo[a] = s32(first);
        hi[a] = s32(last);
    }
    for (s32 z = lo[2]; z <= hi[2]; ++z)
        for (s32 y = lo[1]; y <= hi[1]; ++y)
            for (s32 x = lo[0]; x <= hi[0]; ++x) {
                const Cell c{x,y,z};
                double d2 = 0;
                for (u32 a = 0; a < 3; ++a) {
                    const double start = c[a] * layer.width;
                    const double d = std::max({start - s.centre[a], s.centre[a] - (start + layer.width), 0.});
                    d2 += d * d;
                }
                if (d2 <= r*r) visit(Slot(c));
            }
}

inline void WorldLightGrid2::RebuildCells(const Layer& layer, const Dirty& dirty) {
    const u32 cap = config_.capacity;
    stats.updatedCells += u32(dirty.count());
    if (dirty.all()) ++stats.rebuiltLayers;
    for (u32 slot = 0; slot < cells; ++slot) {
        if (!dirty[slot]) continue;
        const u32 dir = layer.directory + 2 * slot;
        if (!stats.fullBuild && words[dir] == overflow) --stats.overflowCells;
        words[dir] = 0;
        words[dir+1] = Tag(layer.WorldCell(slot));
        std::fill_n(words.begin() + layer.slots + cap * slot, cap, 0u);
        if (!stats.fullBuild) AddRange(dir, 2);
    }
    // Walk in canonical order. All dirty cells are rebuilt, including lamps
    // that did not themselves move but share a cell with a changed lamp.
    for (u32 i = 0; i < current_.size(); ++i) {
        Intersections(current_[i], layer, [&](u32 slot) {
            if (!dirty[slot]) return;
            auto& count = words[layer.directory + 2 * slot];
            if (count < cap) words[layer.slots + slot * cap + count++] = i;
            else if (count == cap) {
                count = overflow;
                ++stats.overflowCells;
            }
        });
    }
    if (!stats.fullBuild)
        for (u32 slot = 0; slot < cells; ++slot)
            if (dirty[slot]) AddRange(layer.slots + slot * cap, cap);
}

inline bool WorldLightGrid2::Update(std::span<const WorldLightRecord> lights, Point camera,
                                    u64 sceneEpoch, u64 snapshot, Config config, bool canonicalSnapshot) {
    changes.clear();
    baseVersion = version;
    const u32 oldOverflow = stats.overflowCells;
    stats = {};
    const auto invalid = [&] {
        words.clear();
        return false;
    };
    lightCount_ = u32(lights.size());
    if (!ValidConfig(config) || lights.size() > std::numeric_limits<u32>::max() - Directory(levels, config.capacity))
        return invalid();
    const u32 global = Directory(levels, config.capacity);
    std::array<Layer, levels> next;
    for (u32 i = 0; i < levels; ++i) {
        auto& layer = next[i];
        layer.width = double(config.firstCell) * (1u << i);
        layer.directory = Directory(i, config.capacity);
        layer.slots = layer.directory + 2*cells;
        for (u32 a = 0; a < 3; ++a) {
            if (!Finite(camera[a])) return invalid();
            const double origin = std::floor(double(camera[a]) / layer.width) - side/2;
            if (origin < std::numeric_limits<s32>::min() || origin > std::numeric_limits<s32>::max() - s32(side) ||
                std::abs(origin * layer.width) > std::numeric_limits<float>::max()) return invalid();
            layer.origin[a] = s32(origin);
        }
    }

    bool full = words.empty() || epoch_ != sceneEpoch || config_ != config ||
                (snapshot != snapshot_ && snapshot != snapshot_ + 1);
    // CaptureWorldLights advances the canonical snapshot on any record change.
    // Raw callers still compare every light, even if they reuse a generation.
    if (canonicalSnapshot && !full && snapshot == snapshot_ && lights.size() == previous_.size() &&
        std::equal(next.begin(), next.end(), layers_.begin(),
                   [](const Layer& a, const Layer& b) { return a.origin == b.origin; })) {
        stats.overflowCells = oldOverflow;
        return true; // The caller still catches up the actual GPU slot.
    }
    current_.resize(lights.size());
    std::vector<u32> globals, changed;
    finiteRadial_ = true;
    for (u32 i = 0; i < lights.size(); ++i) {
        auto& s = current_[i];
        if (!Bounds(lights[i], s)) return invalid();
        if (s.radius < 0) globals.push_back(i);
        // SC can test position_range directly only for finite points and spots.
        const u32 type = lights[i].identity[1];
        finiteRadial_ &= (type == 1u || type == 2u) && s.radius > 0;
        // ID collisions and shifts of a shared index invalidate the delta.
        if ((i && current_[i-1].uid >= s.uid) || (i < previous_.size() && previous_[i].uid != s.uid))
            full = true;
        if (!full && (i >= previous_.size() || previous_[i] != s)) changed.push_back(i);
    }
    if (!full) {
        for (u32 i = lightCount_; i < previous_.size(); ++i) changed.push_back(i);
        if (!changed.empty() && snapshot == snapshot_) full = true;
    }
    stats.fullBuild = full;
    stats.overflowCells = full ? 0 : oldOverflow;
    const bool globalsChanged = full || !std::equal(globals.begin(), globals.end(), words.begin()+global, words.end());
    std::array<Dirty, levels> dirty;
    bool moved = false;
    for (u32 i = 0; i < levels; ++i) {
        auto& mask = dirty[i];
        const auto& layer = next[i];
        const auto& old = layers_[i];
        if (full) {
            mask.set();
            continue;
        }
        if (layer.origin != old.origin) {
            moved = true;
            for (u32 a = 0; a < 3; ++a)
                if (std::abs(s64(layer.origin[a]) - old.origin[a]) >= side) mask.set();
            if (!mask.all()) {
                for (u32 slot = 0; slot < cells; ++slot)
                    if (!old.Contains(layer.WorldCell(slot))) mask.set(slot);
            }
        }
        if (mask.all()) continue;
        const auto mark = [&](u32 slot) { mask.set(slot); };
        for (u32 index : changed) {
            if (index < previous_.size()) Intersections(previous_[index], layer, mark);
            if (index < current_.size()) Intersections(current_[index], layer, mark);
        }
    }
    if (!full && !moved && changed.empty() && snapshot_ == snapshot) return true;

    ++version;
    config_ = config;
    epoch_ = sceneEpoch;
    snapshot_ = snapshot;
    layers_ = next;
    words.resize(global + globals.size());
    whole_ = {0, u32(words.size())};
    const u32 metadata[] = {magic, layout, whole_.count, lightCount_, levels, side, config.capacity,
                            global, u32(globals.size()), std::bit_cast<u32>(config.firstCell),
                            u32(version), u32(version >> 32), u32(snapshot), u32(snapshot >> 32),
                            u32(sceneEpoch), u32(sceneEpoch >> 32)};
    std::copy_n(metadata, descriptor, words.begin());
    AddRange(0, full ? whole_.count : header);
    for (u32 i = 0; i < levels; ++i) {
        const auto& layer = layers_[i];
        auto* desc = words.data() + descriptor + i*layerWords;
        for (u32 a = 0; a < 3; ++a) {
            desc[a] = u32(layer.origin[a]);
            desc[3+a] = std::bit_cast<u32>(float(layer.origin[a] * layer.width));
        }
        desc[6] = std::bit_cast<u32>(float(1. / layer.width));
        desc[7] = layer.directory;
        desc[8] = layer.slots;
        if (dirty[i].any()) RebuildCells(layer, dirty[i]);
    }
    if (globalsChanged) {
        std::copy(globals.begin(), globals.end(), words.begin() + global);
        if (!full) AddRange(global, u32(globals.size()));
    }
    previous_.swap(current_);
    return true;
}

inline std::vector<u32> WorldLightGrid2::Query(Point receiver) const {
    const auto scan = [&] {
        std::vector<u32> all(lightCount_);
        std::iota(all.begin(), all.end(), 0u);
        return all;
    };
    if (words.empty()) return scan();
    for (const auto& layer : layers_) {
        Cell c;
        for (u32 a = 0; a < 3; ++a) {
            if (!Finite(receiver[a])) return scan();
            const double coord = double(receiver[a]) / layer.width;
            // At this magnitude float precision is comparable to a cell.
            if (std::abs(coord) >= (1 << 23)) return scan();
            c[a] = s32(std::floor(coord));
        }
        if (!layer.Contains(c)) continue;
        const u32 slot = Slot(c);
        const u32 n = words[layer.directory + 2 * slot];
        if (n == overflow) return scan();
        const auto global = words.begin() + words[7];
        const auto local = words.begin() + layer.slots + slot * config_.capacity;
        std::vector<u32> result(n + words[8]);
        std::merge(global, words.end(), local, local+n, result.begin());
        return result;
    }
    return scan();
}

// Validate a complete image before publication. The expected generations and
// record count belong to the caller, independent of the candidate header.
inline bool WorldLightGrid2::Validate(std::span<const u32> w, u32 lightCount, u64 sceneEpoch,
                                      u64 snapshot, u64 tableVersion) {
    if (w.size() < header || w[0] != magic || w[1] != layout || w[2] != w.size() ||
        w[3] != lightCount || w[4] != levels || w[5] != side ||
        w[10] != u32(tableVersion) || w[11] != u32(tableVersion >> 32) ||
        w[12] != u32(snapshot) || w[13] != u32(snapshot >> 32) ||
        w[14] != u32(sceneEpoch) || w[15] != u32(sceneEpoch >> 32)) return false;
    const Config config{std::bit_cast<float>(w[9]), w[6]};
    if (!ValidConfig(config) || w[7] != Directory(levels, config.capacity) ||
        w[7] > w.size() || w[8] != w.size() - w[7]) return false;
    const auto globals = w.subspan(w[7]);
    const auto ordered = [lightCount](std::span<const u32> list) {
        for (size_t i = 0; i < list.size(); ++i)
            if (list[i] >= lightCount || (i && list[i-1] >= list[i])) return false;
        return true;
    };
    if (!ordered(globals)) return false;
    Cell finer{};
    for (u32 i = 0; i < levels; ++i) {
        const auto* desc = w.data() + descriptor + i*layerWords;
        Layer layer{{}, double(config.firstCell) * (1u << i), desc[7], desc[8]};
        if (layer.directory != Directory(i, config.capacity) || layer.slots != layer.directory + 2*cells ||
            desc[6] != std::bit_cast<u32>(float(1. / layer.width))) return false;
        for (u32 a = 0; a < 3; ++a) {
            const auto origin = std::bit_cast<s32>(desc[a]);
            const double metres = origin * layer.width;
            if (origin > std::numeric_limits<s32>::max() - s32(side) ||
                std::abs(metres) > std::numeric_limits<float>::max() ||
                desc[3+a] != std::bit_cast<u32>(float(metres))) return false;
            if (i && origin != ((finer[a] + s32(side/2)) >> 1) - s32(side/2)) return false;
            layer.origin[a] = origin;
        }
        finer = layer.origin;
        for (u32 slot = 0; slot < cells; ++slot) {
            const auto dir = layer.directory + 2*slot;
            if (w[dir+1] != Tag(layer.WorldCell(slot))) return false;
            const u32 count = w[dir];
            if (count == overflow) continue;
            if (count > config.capacity) return false;
            const auto local = w.subspan(layer.slots + slot*config.capacity, count);
            if (!ordered(local)) return false;
            for (u32 index : local)
                if (std::binary_search(globals.begin(), globals.end(), index)) return false;
        }
    }
    return true;
}

} // namespace primal::graphics
