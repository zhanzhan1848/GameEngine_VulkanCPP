#pragma once

#include "Graphics/Scene/WorldLightGrid2.h"

namespace primal::graphics {

// Retain the transitions that can connect three interleaved GPU slots. Copy
// the union from the latest image, never intermediate values from old frames.
class WorldLightGridUploads {
    using Range = WorldLightGrid2::WordRange;
    struct Delta {
        u64 base{}, target{};
        std::vector<Range> ranges;
    };
    std::array<Delta, 3> history_{};

public:
    void Record(const WorldLightGrid2& grid) {
        if (grid.version == grid.baseVersion) return;
        history_[grid.version % history_.size()] = {grid.baseVersion, grid.version, grid.changes};
    }

    std::vector<Range> Ranges(const WorldLightGrid2& grid, u64 prior) const {
        const u32 size = u32(grid.Words().size());
        std::vector<Range> result;
        if (prior == grid.version) return result;
        if (!prior || grid.version - prior > history_.size()) return {{0, size}};
        while (prior != grid.version) {
            const auto& delta = history_[(prior + 1) % history_.size()];
            if (delta.base != prior || delta.target != prior + 1) return {{0, size}};
            result.insert(result.end(), delta.ranges.begin(), delta.ranges.end());
            prior = delta.target;
        }
        std::sort(result.begin(), result.end(), [](Range a, Range b) { return a.offset < b.offset; });
        size_t n = 0;
        for (auto r : result) {
            // A shrinking global list or capacity can remove earlier slices.
            if (r.offset >= size) continue;
            r.count = std::min(r.count, size - r.offset);
            if (n && r.offset <= result[n-1].offset + result[n-1].count) {
                auto& last = result[n-1];
                last.count = std::max(last.count, r.offset + r.count - last.offset);
            } else result[n++] = r;
        }
        result.resize(n);
        return result;
    }
};

} // namespace primal::graphics
