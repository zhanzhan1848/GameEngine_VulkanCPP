#pragma once

#include "Engine/Graphics/RHI/Core/RHIMeshAsset.h"
#include "Engine/Simulation/SoftBodyCook.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <span>
#include <string_view>
#include <vector>

namespace primal::tests::dawn_sponza {

// Jolt is excluded from the WebAssembly build. Use the engine's soft-body
// cooker and solve the hanging grid with compliant distance constraints.
// Each Sponza curtain/valance is a separate mesh aligned with the XY plane.
// Bind the original folds and UV seams to the grid using rest-space weights.
class DawnPlayCloth {
    using Vec = primal::math::v3;
public:
    // Same layout as SceneDataAdapter's interleaved RenderMesh.
    struct Vertex {
        float x, y, z;
        u32 colorSigns, normal, tangent;
        float u, v;
    };
    static_assert(sizeof(Vertex) == 32);

    static bool IsCloth(std::string_view path) {
        return path.find("Sponza_Curtain_") != path.npos || path.find("Sponza_Fabric_") != path.npos;
    }

    bool Initialize(const graphics::rhi::RHIMeshAsset& asset) {
        *this = {};
        const u32 n = asset.num_vertices;
        if (!n || !asset.num_indices || asset.num_indices % 3 ||
            (asset.index_size != 2 && asset.index_size != 4) ||
            asset.position_buffer.size() != size_t(n) * 12 ||
            asset.index_buffer.size() != size_t(asset.num_indices) * asset.index_size ||
            asset.element_buffer.size() % n) return false;
        const size_t stride = asset.element_buffer.size() / n;
        if (stride != 20 && stride != 24) return false;
        vertices_.resize(n);
        skin_.resize(n);
        Vec low{1e6f, 1e6f, 1e6f}, high{-1e6f, -1e6f, -1e6f};
        for (u32 i = 0; i < n; ++i) {
            Vertex& v = vertices_[i];
            const auto* element = asset.element_buffer.data() + i * stride;
            std::memcpy(&v.x, asset.position_buffer.data() + i * 12, 12);
            std::memcpy(&v.colorSigns, element, 12);
            std::memcpy(&v.u, element + stride - 8, 8);
            const Vec p{v.x, v.y, v.z};
            skin_[i].rest = p;
            for (int k = 0; k < 3; ++k) {
                if (!std::isfinite(p[k])) return false;
                low[k] = std::min(low[k], p[k]);
                high[k] = std::max(high[k], p[k]);
            }
        }
        boundsMin_ = low;
        boundsMax_ = high;
        // Cache the coefficients of dP/du for the original triangles.
        for (u32 i = 0; i < asset.num_indices; i += 3) {
            Face face{};
            for (u32 j = 0; j < 3; ++j) {
                std::memcpy(&face.index[j], asset.index_buffer.data() + (i+j)*asset.index_size, asset.index_size);
                if (face.index[j] >= n) return false;
            }
            const auto& a = vertices_[face.index[0]];
            const auto& b = vertices_[face.index[1]];
            const auto& c = vertices_[face.index[2]];
            const float det = (b.u-a.u)*(c.v-a.v) - (c.u-a.u)*(b.v-a.v);
            if (std::abs(det) > 1e-10f) {
                face.du1 = (c.v-a.v) / det;
                face.du2 = (a.v-b.v) / det;
            }
            faces_.push_back(face);
        }

        // The attachment band contains the folds wrapped around the support.
        simulation::soft_cloth_cook_desc desc;
        desc.width_m = high.x - low.x;
        desc.height_m = high.y - low.y - .10f;
        if (desc.width_m < .1f || desc.height_m < .1f || desc.width_m > 20 || desc.height_m > 20) return false;
        desc.origin_x = low.x;
        desc.origin_y = low.y;
        desc.origin_z = (low.z + high.z) * .5f;
        padding_ = std::min(.14f, (high.z - low.z) * .5f) + .025f;
        nx_ = desc.nx = 1 + u32(std::ceil(desc.width_m / .18f));
        desc.ny = 1 + u32(std::ceil(desc.height_m / .18f));
        std::vector<u32> pinned(nx_);
        for (u32 i = 0; i < nx_; ++i) pinned[i] = nx_ * (desc.ny - 1) + i;
        desc.fixed_vertices = pinned.data();
        desc.fixed_count = nx_;
        simulation::soft_cooked_cloth cooked;
        if (simulation::soft_cook_cloth(desc, cooked) != simulation::soft_cook_error::ok) return false;
        for (u32 i = 0; i < cooked.vertex_count; ++i) {
            const float* xyz = &cooked.positions_xyz_m[3*i];
            const Vec p{xyz[0], xyz[1], xyz[2]};
            nodes_.push_back({p, p, p, cooked.inv_mass[i]});
        }
        for (u32 i = 0; i < cooked.vertex_count; ++i) {
            const u32 x = i % nx_, y = i / nx_;
            // Warp/weft, diagonal shear and softer two-edge bend springs.
            if (x) AddLink(i, i-1, 1e-5f);
            if (y) AddLink(i, i-nx_, 1e-5f);
            if (x && y) {
                AddLink(i, i-nx_-1, 8e-5f);
                AddLink(i-1, i-nx_, 8e-5f);
            }
            if (x >= 2) AddLink(i, i-2, .003f);
            if (y >= 2) AddLink(i, i-2*nx_, .003f);
        }
        for (auto& s : skin_) {
            const float u = (s.rest.x-low.x) * (nx_-1) / desc.width_m;
            const float v = std::min(float(desc.ny-1), (s.rest.y-low.y) * (desc.ny-1) / desc.height_m);
            const u32 x = std::min(nx_-2, u32(u)), y = std::min(desc.ny-2, u32(v));
            s.cell = x + nx_ * y;
            s.u = u-x;
            s.v = v-y;
        }
        return true;
    }

    std::span<const Vertex> Vertices() const { return vertices_; }

    // Called after each 120 Hz orb step (8 m/s launch advances 6.7 cm, less
    // than one radius). Test the last deformed triangles, including the gaps
    // and folds of the valances. Only the renderer's Step rebuilds that mesh.
    bool CollideOrb(Vec& position, Vec& velocity, float radius) {
        if (nodes_.empty() || !(radius > 0)) return false;
        for (int i = 0; i < 3; ++i)
            if (position[i] < boundsMin_[i]-radius || position[i] > boundsMax_[i]+radius) return false;

        float best = radius * radius;
        const Face* hit = nullptr;
        Vec separation{};
        for (const auto& face : faces_) {
            const Vec a = Position(face.index[0]), b = Position(face.index[1]), c = Position(face.index[2]);
            if (std::min({a.x,b.x,c.x}) > position.x + radius || std::max({a.x,b.x,c.x}) < position.x - radius ||
                std::min({a.y,b.y,c.y}) > position.y + radius || std::max({a.y,b.y,c.y}) < position.y - radius) continue;
            const Vec d = Separation(position, a, b, c);
            const float distance2 = Dot(d,d);
            if (distance2 < best) {
                best = distance2;
                hit = &face;
                separation = d;
            }
        }
        if (!hit) return false;
        const Vec normal = Unit(separation, Unit(-velocity, {0,0,1}));
        position += normal * (radius + .001f - std::sqrt(best));

        // Distribute an impulse over the struck face's grid bindings. A pinned
        // support absorbs its share. Verlet velocities live in the prior pose.
        auto bindings = [&](auto visit) {
            for (u32 i : hit->index) {
                const auto& s = skin_[i];
                visit(nodes_[s.cell], (1-s.u)*(1-s.v)/3);
                visit(nodes_[s.cell+1], s.u*(1-s.v)/3);
                visit(nodes_[s.cell+nx_], (1-s.u)*s.v/3);
                visit(nodes_[s.cell+nx_+1], s.u*s.v/3);
            }
        };
        float moving = 0;
        bindings([&](const Node& n, float weight) {
            moving += weight * Dot(n.position-n.previous, normal) / tick;
        });
        const float closing = std::clamp(moving,-2.f,2.f) - Dot(velocity,normal);
        if (closing > 0) {
            const float impulse = closing * 1.32f;
            velocity += normal * impulse;
            bindings([&](Node& n, float weight) {
                if (n.invMass) n.previous += normal * (weight * tick * std::min(3.f, impulse*.4f));
            });
        }
        return true;
    }

    void Step(float dt, std::array<float,3> robotFeet, float radius, float height) {
        if (nodes_.empty() || !(dt > 0) || !(radius > 0) || height < 2*radius) return;
        const Vec feet{robotFeet[0], robotFeet[1], robotFeet[2]};
        pending_ += std::min(.1f, dt);
        const int steps = int(pending_ / tick);
        if (!steps) return;
        if (!started_) previousFeet_ = feet;
        started_ = true;
        for (int step = 1; step <= steps; ++step) {
            const Vec p = previousFeet_ + (feet - previousFeet_) * (float(step) / steps);
            Simulate(p, radius, height);
        }
        pending_ -= steps * tick;
        previousFeet_ = feet;
        Deform(feet, radius, height);
    }

private:
    struct Node { Vec rest, position, previous; float invMass; };
    struct Link { u32 a, b; float length, compliance, lambda; };
    struct Binding { Vec rest, normal, tangent; u32 cell; float u, v; };
    struct Face { u32 index[3]; float du1, du2; };
    static constexpr float tick = 1.f / 60.f;
    u32 nx_{};
    float padding_{}, time_{}, pending_{};
    bool started_{};
    Vec previousFeet_{}, boundsMin_{}, boundsMax_{};
    std::vector<Node> nodes_;
    std::vector<Link> links_;
    std::vector<Binding> skin_;
    std::vector<Face> faces_;
    std::vector<Vertex> vertices_;

    static float Dot(Vec a, Vec b) { return a.x*b.x + a.y*b.y + a.z*b.z; }
    static Vec Cross(Vec a, Vec b) { return {a.y*b.z-a.z*b.y, a.z*b.x-a.x*b.z, a.x*b.y-a.y*b.x}; }
    Vec Position(u32 i) const {
        const auto& v = vertices_[i];
        return {v.x, v.y, v.z};
    }
    static Vec Separation(Vec p, Vec a, Vec b, Vec c) {
        const Vec n = Cross(b-a, c-a);
        const float n2 = Dot(n,n);
        if (n2 > 1e-16f && Dot(Cross(b-a,p-a),n) >= 0 &&
            Dot(Cross(c-b,p-b),n) >= 0 && Dot(Cross(a-c,p-c),n) >= 0)
            return n * (Dot(p-a,n)/n2);
        Vec best = p-a;
        auto edge = [&](Vec from, Vec to) {
            const Vec e = to-from;
            if (Dot(e,e) < 1e-16f) return;
            const Vec d = (p-from) - e * std::clamp(Dot(p-from,e)/Dot(e,e), 0.f, 1.f);
            if (Dot(d,d) < Dot(best,best)) best = d;
        };
        edge(a,b); edge(b,c); edge(c,a);
        return best;
    }
    static Vec Unit(Vec v, Vec fallback) {
        const float sq = Dot(v,v);
        return sq > 1e-16f ? v / std::sqrt(sq) : fallback;
    }
    void AddLink(u32 a, u32 b, float compliance) {
        if (!nodes_[a].invMass && !nodes_[b].invMass) return;
        const Vec d = nodes_[a].rest - nodes_[b].rest;
        links_.push_back({a, b, std::sqrt(Dot(d,d)), compliance / (tick*tick), 0});
    }
    static void Contact(Vec& p, Vec feet, float radius, float height, float extra) {
        Vec axis = feet;
        axis.y = std::clamp(float(p.y), feet.y + radius, feet.y + height - radius);
        const Vec delta = p - axis;
        const float r = radius + extra;
        if (Dot(delta,delta) < r*r) p = axis + Unit(delta, {0,0,1}) * r;
        if (p.y < 0) p.y = 0;
    }
    void Simulate(Vec feet, float radius, float height) {
        time_ += tick;
        for (auto& n : nodes_) {
            if (!n.invMass) continue;
            // A weak, always positive Z gust, with phase varying across the cloth.
            const float wind = .70f + .45f * std::sin(time_*3.f - n.rest.x*2.f + n.rest.y*1.7f);
            const Vec acceleration = Vec{0, -9.81f, wind} + (n.rest - n.position) * 1.6f;
            const Vec delta = (n.position - n.previous) * .972f + acceleration * (tick*tick);
            n.previous = n.position;
            n.position += delta;
        }
        for (auto& c : links_) c.lambda = 0;
        for (int pass = 0; pass < 5; ++pass) {
            for (auto& c : links_) {
                auto& a = nodes_[c.a];
                auto& b = nodes_[c.b];
                const Vec d = a.position - b.position;
                const float length = std::sqrt(Dot(d,d));
                if (length < 1e-7f) continue;
                const float lambda = (c.length - length - c.compliance*c.lambda) /
                                     (a.invMass + b.invMass + c.compliance);
                c.lambda += lambda;
                const Vec correction = d * (lambda / length);
                a.position += correction * a.invMass;
                b.position -= correction * b.invMass;
            }
            for (auto& n : nodes_) if (n.invMass) Contact(n.position, feet, radius, height, padding_);
        }
    }

    // ForwardPBR.wgsl reads XY as UNORM16 and reconstructs Z. Keep the
    // rounded pair inside the unit disk even for grazing normals.
    static u32 PackXY(Vec v) {
        auto pack = [](float f) { return primal::math::pack_unit_float<16>(.5f + f * .49998f); };
        return pack(v.x) | (pack(v.y) << 16);
    }
    void Deform(Vec feet, float radius, float height) {
        auto offset = [&](u32 i) { return nodes_[i].position - nodes_[i].rest; };
        boundsMin_ = {1e6f, 1e6f, 1e6f};
        boundsMax_ = {-1e6f, -1e6f, -1e6f};
        for (u32 i = 0; i < skin_.size(); ++i) {
            auto& s = skin_[i];
            auto row = [&](u32 j) { return offset(j)*(1-s.u) + offset(j+1)*s.u; };
            Vec p = s.rest + row(s.cell)*(1-s.v) + row(s.cell+nx_)*s.v;
            // Also project the fine folds between simulated control points.
            if (s.rest.y < nodes_.back().rest.y) Contact(p, feet, radius, height, .01f);
            auto& v = vertices_[i];
            v.x = p.x; v.y = p.y; v.z = p.z;
            for (int axis = 0; axis < 3; ++axis) {
                boundsMin_[axis] = std::min(boundsMin_[axis], p[axis]);
                boundsMax_[axis] = std::max(boundsMax_[axis], p[axis]);
            }
            s.normal = s.tangent = Vec{};
        }
        for (const auto& face : faces_) {
            const Vec a = Position(face.index[0]);
            const Vec b = Position(face.index[1])-a, c = Position(face.index[2])-a;
            const Vec normal = Cross(b,c);
            const Vec tangent = b*face.du1 + c*face.du2;
            for (u32 i : face.index) {
                skin_[i].normal += normal;
                skin_[i].tangent += tangent;
            }
        }
        for (u32 i = 0; i < skin_.size(); ++i) {
            auto& v = vertices_[i];
            const auto& s = skin_[i];
            const Vec n = Unit(s.normal, {0,0,1});
            const Vec t = Unit(s.tangent - n*Dot(n,s.tangent), {1,0,0});
            v.normal = PackXY(n);
            v.tangent = PackXY(t);
            v.colorSigns = (v.colorSigns & ~0x06000000u) | (n.z >= 0 ? 0x02000000u : 0u)
                                                          | (t.z >= 0 ? 0x04000000u : 0u);
        }
    }
};

} // namespace primal::tests::dawn_sponza
