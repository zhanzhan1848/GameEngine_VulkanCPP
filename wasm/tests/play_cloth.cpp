// c++ -O2 -std=c++20 -I. -IEngine -IEngine/Common wasm/tests/play_cloth.cpp Engine/Simulation/SoftBodyCook.cpp -o /tmp/play_cloth
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "EngineTest/IntegrationTests/DawnPlayCloth.h"
#include <cassert>
#include <cmath>
#include <cstdio>

using primal::graphics::rhi::RHIMeshAsset;
using primal::tests::dawn_sponza::DawnPlayCloth;

namespace {
constexpr u32 columns = 27, rows = 29;
constexpr float dt = 1.f / 60;

// Both engine vertex-element layouts. Use the same height, spacing, fold
// thickness and winding as a ground-level Sponza curtain.
RHIMeshAsset Sheet(u32 stride, u32 indexSize) {
    RHIMeshAsset m{};
    m.num_vertices = columns * rows;
    m.num_indices = (columns-1)*(rows-1)*6;
    m.index_size = indexSize;
    m.position_buffer.resize(12*m.num_vertices);
    m.element_buffer.resize(stride*m.num_vertices);
    m.index_buffer.resize(indexSize*m.num_indices);
    u32 cursor = 0;
    for (u32 i = 0; i < m.num_vertices; ++i) {
        const u32 x = i % columns, y = i / columns;
        const float xyz[]{.1f*x - 1.3f, .1f*y, 2.f + .09f*std::sin(1.f*x)};
        const float uv[]{float(x)/(columns-1), float(y)/(rows-1)};
        const u32 colorSigns = 0x03112233;
        std::memcpy(m.position_buffer.data()+12*i, xyz, sizeof(xyz));
        std::memcpy(m.element_buffer.data()+i*stride, &colorSigns, 4);
        std::memcpy(m.element_buffer.data()+(i+1)*stride-8, uv, 8);
        if (x && y) {
            for (auto j : {i-columns-1, i-columns, i, i-columns-1, i, i-1}) {
                std::memcpy(m.index_buffer.data()+cursor*indexSize, &j, indexSize);
                ++cursor;
            }
        }
    }
    return m;
}

float MeanOffset(const DawnPlayCloth& cloth) {
    float sum = 0;
    for (auto& p : cloth.Vertices()) sum += p.z - (2.f + .09f*std::sin(p.u*(columns-1)));
    return sum / cloth.Vertices().size();
}

void Exercise(float direction) {
    DawnPlayCloth cloth, grouped;
    assert(cloth.Initialize(Sheet(24,2)));
    assert(grouped.Initialize(Sheet(20,4)));
    const float start = direction > 0 ? 0.f : 4.f;
    const std::array<float,3> feet{0,0,start};
    for (int i = 0; i < 90; ++i) cloth.Step(dt, feet, .4f, 1.8f);
    for (int i = 0; i < 45; ++i) grouped.Step(2*dt, feet, .4f, 1.8f);
    const float wind = MeanOffset(cloth);
    assert(wind > .02f && wind < .25f);
    assert(std::abs(MeanOffset(grouped)-wind) < 1e-6f);
    const u32 center = (rows/2)*columns + columns/2;
    const auto before = cloth.Vertices()[center];
    float peak = 0, minDistance = 10;
    bool normalChanged = false;
    float z = start;
    for (int f = 0; f < 90; ++f) {
        z += direction*.06f;
        cloth.Step(dt, {0,0,z}, .4f, 1.8f);
        const auto v = cloth.Vertices();
        assert(v.size() == rows*columns);
        for (u32 i = 0; i < v.size(); ++i) {
            const auto& p = v[i];
            assert(std::isfinite(p.x+p.y+p.z) && p.y >= 0);
            assert(p.u == float(i%columns)/(columns-1) && p.v == float(i/columns)/(rows-1));
            assert((p.colorSigns & 0x01ffffff) == 0x01112233);
            const float dy = p.y - std::clamp(p.y, .4f, 1.4f);
            const float dz = p.z - z;
            minDistance = std::min(minDistance, std::sqrt(p.x*p.x + dy*dy + dz*dz));
            if (i/columns == rows-1) {
                assert(std::abs(p.z - (2.f + .09f*std::sin(float(i%columns)))) < 1e-6f);
                assert(std::abs(p.y - 2.8f) < 1e-6f);
            }
        }
        peak = std::max(peak, direction * (v[center].z - before.z));
        normalChanged |= v[center].normal != before.normal;
    }
    assert(minDistance >= .4f && minDistance < .6f);
    assert(peak > .5f && normalChanged);
    for (int i = 0; i < 360; ++i) cloth.Step(dt, {0,0,z}, .4f, 1.8f);
    assert(std::abs(MeanOffset(cloth)-wind) < .15f);
}

void OrbImpact(float direction) {
    using primal::math::v3;
    DawnPlayCloth cloth;
    assert(cloth.Initialize(Sheet(24,2)));
    for (int i = 0; i < 60; ++i) cloth.Step(dt, {0,0,0}, .4f, 1.8f);
    auto control = cloth;
    v3 p{3, 1.25f, 2}, velocity{0,0,direction*8};
    assert(!cloth.CollideOrb(p, velocity, .12f));
    p = {.1f, 1.25f, 2.f-direction};
    bool hit = false;
    for (int i = 0; i < 30; ++i) {
        p += velocity * (dt*.5f);
        const auto incoming = p;
        if (cloth.CollideOrb(p, velocity, .12f)) {
            assert(direction * (p.z - incoming.z) < 0);
            assert(direction * velocity.z < 0);
            hit = true;
            break;
        }
        if (i%2) {
            cloth.Step(dt, {0,0,0}, .4f, 1.8f);
            control.Step(dt, {0,0,0}, .4f, 1.8f);
        }
    }
    assert(hit);
    cloth.Step(dt, {0,0,0}, .4f, 1.8f);
    control.Step(dt, {0,0,0}, .4f, 1.8f);
    float kick = 0;
    for (u32 i = 0; i < cloth.Vertices().size(); ++i)
        kick = std::max(kick, direction * (cloth.Vertices()[i].z - control.Vertices()[i].z));
    assert(kick > .001f);
}
} // namespace

int main() {
    assert(DawnPlayCloth::IsCloth("models/Sponza/Sponza_Curtain_Blue_diffuse.png"));
    assert(DawnPlayCloth::IsCloth("Sponza_Fabric_Red_diffuse.png"));
    assert(!DawnPlayCloth::IsCloth("Sponza_FlagPole_diffuse.png"));
    assert(!DawnPlayCloth::IsCloth("Sponza_Floor_diffuse.png"));
    DawnPlayCloth cloth;
    auto bad = Sheet(24, 2);
    bad.index_buffer[0] = bad.index_buffer[1] = 0xff;
    assert(!cloth.Initialize(bad));
    Exercise(1);
    Exercise(-1);
    OrbImpact(1);
    OrbImpact(-1);
    std::puts("Sponza cloth: wind, anchors, capsule, two-sided orb impacts, recovery and vertex layout passed");
}
