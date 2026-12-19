// P4.1 CPU candidate coverage, incremental replay and table validation.
#include "Graphics/Scene/WorldLightGridUploads.h"

#include <algorithm>
#include <bit>
#include <cmath>
#include <limits>
#include <iostream>
#include <stdexcept>
#include <vector>

namespace {
using namespace primal;
using namespace primal::graphics;
using Grid = WorldLightGrid2;
using Point = Grid::Point;
using Records = std::vector<WorldLightRecord>;
using Words = std::vector<u32>;

void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

Point at(float x) { return {x, .5f, .5f}; }

WorldLightRecord lamp(u32 uid, float x, float radius, u32 type = 1) {
    WorldLightRecord r{};
    r.identity[0] = uid;
    r.identity[1] = type;
    r.identity[3] = 1;
    r.position_range = {x, .5f, .5f, radius};
    r.color_intensity = {1, 1, 1, 1};
    r.direction_outer = {0, 0, 1, .8f};
    r.cone_bias = {.9f, 0, 0, 0};
    if (type == 3) {
        r.half_right_area = {3.5f, 0, 0, 7};
        r.half_up_sides = {0, .5f, 0, 1};
    }
    return r;
}

// Independent point support, without using grid bounds, levels or ring addresses.
// The fixture's rectangle lies in XY. Test the closest emitter point, not its
// inflated sphere. Spots conservatively keep the entire range sphere.
bool supports(const WorldLightRecord& light, Point p) {
    const auto& v = light.position_range;
    if (light.identity[1] == 0 || v.w <= 0) return true;
    double dx = std::abs(double(p[0]) - v.x), dy = std::abs(double(p[1]) - v.y);
    if (light.identity[1] == 3) {
        dx = std::max(0., dx - light.half_right_area.x);
        dy = std::max(0., dy - light.half_up_sides.y);
    }
    const double dz = double(p[2]) - v.z;
    return dx*dx + dy*dy + dz*dz < double(v.w)*v.w;
}

void checkPoint(const Grid& grid, const Records& lights, Point p) {
    auto candidates = grid.Query(p);
    for (size_t i = 0; i < candidates.size(); ++i)
        require(candidates[i] < lights.size() && (!i || candidates[i-1] < candidates[i]),
                "out-of-range, duplicate or reordered candidate");
    for (u32 i = 0; i < lights.size(); ++i)
        if (supports(lights[i], p))
            require(std::binary_search(candidates.begin(), candidates.end(), i), "missing supported light");
}

void step(Grid& grid, const Records& lights, Point camera, u64 epoch, u64 snapshot) {
    const u64 prior = grid.version;
    auto replay = grid.Words();
    Grid fresh;
    require(grid.Update(lights, camera, epoch, snapshot) && fresh.Update(lights, camera, epoch, snapshot),
            "valid update rejected");
    require(Grid::Validate(grid.Words(), u32(lights.size()), epoch, snapshot, grid.version), "invalid candidate table");
    // Only live candidates matter. Unused words in a fixed slice are padding.
    const auto& a = grid.Words();
    const auto& b = fresh.Words();
    require(a[8] == b[8] && std::equal(a.begin()+a[7], a.end(), b.begin()+b[7]), "global list differs");
    for (u32 i = 0; i < Grid::levels; ++i) {
        const u32 desc = Grid::descriptor + i*Grid::layerWords;
        const u32 dir = a[desc+7], slots = a[desc+8];
        require(std::equal(a.begin()+desc, a.begin()+desc+Grid::layerWords, b.begin()+desc), "layer differs");
        for (u32 slot = 0; slot < Grid::cells; ++slot) {
            const u32 count = a[dir + 2*slot], first = slots + slot*a[6];
            require(count == b[dir + 2*slot] && (count == Grid::overflow ||
                    std::equal(a.begin()+first, a.begin()+first+count, b.begin()+first)), "cell differs from full build");
        }
    }

    replay.resize(grid.Words().size());
    for (auto range : grid.RangesFor(prior)) {
        require(range.offset <= replay.size() && range.count <= replay.size() - range.offset,
                "patch outside table");
        std::copy_n(grid.Words().begin() + range.offset, range.count, replay.begin() + range.offset);
    }
    require(replay == grid.Words(), "incomplete change ranges");
    for (float x : {-64.f, -8.f, -.25f, .25f, 7.75f, 8.25f, 15.75f, 16.f, 32.f, 63.5f, 64.f})
        checkPoint(grid, lights, at(x));
    for (const auto& light : lights) {
        const auto& v = light.position_range;
        checkPoint(grid, lights, {v.x, v.y, v.z});
    }
}

void motionAndEdits() {
    Records lights{lamp(10, -.25f, .18f), lamp(20, 200, 1, 0), lamp(30, 3.25f, .25f, 3),
                   lamp(40, 200, 0), lamp(50, 8.25f, .2f, 2), lamp(60, 63.5f, .2f)};
    Grid g;
    u64 snapshot = 1;
    step(g, lights, at(.25f), 1, snapshot);
    require(g.stats.fullBuild && g.Words()[8] == 2, "initial build or global partition");
    require(!g.HasOnlyFiniteRadialLights(), "mixed snapshot certified as finite points");
    require(g.Query(at(-.25f)) == Words{0,1,2,3}, "ordered local/global merge or rectangle extent");
    require(g.Query(at(.25f)) == Words{1,2,3}, "finest level should exclude the adjacent point");
    require(g.Query(at(8.25f)) == Words{1,3,4} && g.Query(at(16.25f)) == Words{1,3} &&
            g.Query(at(63.5f)) == Words{1,3,5}, "coarse levels fell back inside coverage");
    require(g.Query(at(64.f)) == Words{0,1,2,3,4,5}, "upper edge must fall back to all lights");

    step(g, lights, at(-.25f), 1, snapshot);
    require(g.Words()[16] == u32(-9) && !g.stats.fullBuild && g.stats.updatedCells == 4*16*16,
            "negative floor or one-slab ring shift");
    step(g, lights, at(15.75f), 1, snapshot);
    require(g.stats.rebuiltLayers == 1, "one whole layer crossed");
    step(g, lights, {-150, 145, -170}, 1, snapshot);
    require(g.stats.rebuiltLayers == 4, "teleport must rebuild all four layers");

    const Point eye = at(.25f);
    step(g, lights, eye, 1, snapshot);
    lights[0].color_intensity.w = 0;
    step(g, lights, eye, 1, ++snapshot);
    require(!g.stats.updatedCells, "intensity-only change rebuilt cells");
    const auto skippedBase = g.version;
    lights[0].position_range.x = -4.25f;
    step(g, lights, eye, 1, ++snapshot);
    require(!g.stats.fullBuild && g.stats.updatedCells > 0, "local movement did not update incrementally");
    lights[0].position_range.w = 3.5f;
    step(g, lights, eye, 1, ++snapshot);
    const auto missed = g.RangesFor(skippedBase);
    require(g.baseVersion != skippedBase && missed.size() == 1 && missed[0].offset == 0 &&
            missed[0].count == g.Words().size(), "stale base must get the complete table");

    lights[0].position_range.w = 0.f;
    step(g, lights, eye, 1, ++snapshot);
    require(g.Words()[8] == 3, "unbounded light missing from global list");
    lights[0].position_range.w = .18f;
    step(g, lights, eye, 1, ++snapshot);
    require(g.Words()[8] == 2, "finite light stayed global");

    lights.push_back(lamp(70, 2.25f, .2f));
    step(g, lights, eye, 1, ++snapshot);
    lights.back().identity[0] = id::new_generation(70);
    lights.back().position_range.z = -3;
    step(g, lights, eye, 1, ++snapshot);
    require(g.stats.fullBuild, "same slot with a new generation reused old identity");
    lights.erase(lights.begin() + 2);
    step(g, lights, eye, 1, ++snapshot);
    require(g.stats.fullBuild, "shifted canonical indices require a rebuild");
    step(g, lights, eye, 2, ++snapshot);
    require(g.stats.fullBuild, "scene epoch reused stale candidates");
    step(g, lights, eye, 2, snapshot + 2);
    require(g.stats.fullBuild, "snapshot gap trusted an incomplete delta");
    lights[1].identity[0] = lights[0].identity[0];
    step(g, lights, eye, 2, snapshot + 3);
    require(g.stats.fullBuild, "conflicting IDs enabled incremental update");
    step(g, {}, eye, 2, snapshot + 4);
    require(g.Query(eye).empty(), "empty snapshot retained candidates");
}

void limitsAndFaults() {
    Grid g;
    const auto eye = at(.5f);
    Records lights{lamp(1, .5f, .1f), lamp(2, .6f, .1f), lamp(3, 4.5f, .1f)};
    require(g.Update(lights, eye, 1, 1, {1.f, 1}), "capacity-one update");
    require(g.stats.overflowCells && g.Query(eye) == Words{0,1,2} && g.Query(at(4.5f)) == Words{2},
            "overflow must fall back for the whole cell only");

    step(g, lights, eye, 1, 2);
    const auto& w = g.Words();
    const u32 directory = w[23], slice = w[24];
    require(w[directory] == 2 && w[slice] == 0 && w[slice+1] == 1, "unexpected ring slot zero");
    auto corrupt = [&](u32 offset, u32 value) {
        auto bad = w;
        bad[offset] = value;
        require(!Grid::Validate(bad, 3, 1, 2, g.version), "corrupt grid accepted");
    };
    corrupt(0, w[0] ^ 1);
    corrupt(1, w[1] ^ 1);
    corrupt(23, ~u32(0));
    corrupt(24, u32(w.size()));
    corrupt(directory, w[6] + 1);
    corrupt(directory + 1, w[directory + 1] ^ 1);
    corrupt(slice, 3);
    corrupt(slice + 1, 0);
    const u64 high = u64(1) << 32;
    require(!Grid::Validate({w.data(), w.size()-1}, 3, 1, 2, g.version) &&
            !Grid::Validate(w, 3, 1, 2 + high, g.version) &&
            !Grid::Validate(w, 3, 1, 2, g.version + high) &&
            !Grid::Validate(w, 3, 1 + high, 2, g.version) &&
            !Grid::Validate(w, 2, 1, 2, g.version), "truncated or wrong-generation table accepted");

    for (u32 count : {65u, 257u}) {
        lights.clear();
        for (u32 i = 0; i + 1 < count; ++i) lights.push_back(lamp(8000+i, 500, .2f));
        lights.push_back(lamp(id::new_generation(7002), .5f, .2f));
        require(g.Update(lights, eye, count, 1) && g.Query(eye) == Words{count-1},
                "unique high-index contributor was truncated");
    }
    step(g, {lamp(1, 131072.5f, .25f), lamp(2, 0, .1f)}, at(131072.5f), 300, 1);
    Records area{lamp(1, 10.f, std::numeric_limits<float>::max(), 3)};
    require(g.Update(area, eye, 300, 2) && g.Words()[8] == 1, "expanded area range must become global");
    // Fast-math can discard a constant NaN assignment to a SIMD lane.
    const volatile u32 nanBits = 0x7fc00001u;
    area[0].position_range.x = std::bit_cast<float>(u32(nanBits));
    require(!g.Update(area, eye, 300, 3) && g.Words().empty(), "non-finite centre retained stale data");
    require(!g.Update(lights, at(1e30f), 301, 1) && g.Words().empty(), "unsafe cell conversion kept a table");
}
void slotUploads() {
    Grid grid;
    WorldLightGridUploads uploads;
    Records lights{lamp(1, -1, .25f), lamp(2, 4, .5f)};
    Words slot;
    u64 prior = 0;
    for (u64 frame = 1; frame <= 8; ++frame) {
        lights[0].position_range.x += .55f;
        require(grid.Update(lights, at(-2.f + frame * .45f), 9, frame), "update for slot replay");
        uploads.Record(grid);
        if (frame != 1 && frame != 4 && frame != 8) continue;
        const auto ranges = uploads.Ranges(grid, prior);
        slot.resize(grid.Words().size());
        u32 written = 0;
        for (auto [offset, count] : ranges) {
            std::copy_n(grid.Words().begin()+offset, count, slot.begin()+offset);
            written += count;
        }
        require(slot == grid.Words(), "interleaved slot upload lost a delta");
        require(frame == 4 ? written < slot.size() : written == slot.size(), "wrong full/partial upload");
        prior = grid.version;
        require(uploads.Ranges(grid, prior).empty(), "unchanged slot rewritten");
    }
    // A camera move inside the same cells does not invalidate the CPU image.
    // An older GPU slot still needs the intervening changes.
    require(grid.Update(lights, at(1.75f), 9, 8, {}, true) && grid.version == prior &&
            grid.changes.empty() && !uploads.Ranges(grid, prior - 1).empty(), "static slot catch-up");
    require(grid.Update(lights, at(2.25f), 9, 8, {}, true) && grid.version == prior + 1 &&
            grid.stats.updatedCells > 0, "canonical snapshot skipped camera crossing");
    require(grid.HasOnlyFiniteRadialLights(), "finite point snapshot missed");
    WorldLightGridUploads gap;
    gap.Record(grid);
    require(gap.Ranges(grid, grid.version - 2).front().count == slot.size(), "missing middle transition accepted");
    lights[1] = lamp(2, 4, .5f, 3);
    require(grid.Update(lights, at(2.25f), 9, 9, {}, true) && !grid.HasOnlyFiniteRadialLights(),
            "area light cannot use centre distance");
    lights[1] = lamp(2, 4, 0);
    require(grid.Update(lights, at(2.25f), 9, 10, {}, true) && !grid.HasOnlyFiniteRadialLights(),
            "unbounded light cannot use centre distance");
}
} // namespace

int main() {
    try {
        motionAndEdits();
        slotUploads();
        limitsAndFaults();
        std::cout << "PASS CPU WLG2 incremental coverage and faults\n";
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "FAIL CPU WLG2: " << e.what() << '\n';
        return 1;
    }
}
