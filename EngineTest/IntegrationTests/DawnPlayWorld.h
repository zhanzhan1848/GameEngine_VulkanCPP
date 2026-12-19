#pragma once

#include "Engine/Utilities/MathTypes.h"
#include <array>
#include <functional>
#include <memory>
#include <vector>

namespace primal::graphics::ray_geometry { struct MeshBLAS; }

namespace primal::tests::dawn_sponza {

// The web build excludes Jolt. Share the identity-transformed, immutable BVHs
// already built by the Sponza renderer instead of loading a second collision mesh.
class DawnPlayWorld {
    using Vec = primal::math::v3;
public:
    static constexpr float kHeight = 1.8f, kRadius = .4f, kOrbRadius = .12f;
    static constexpr int kMaxOrbs = 5;

    struct Input {
        float forward{}, right{};           // W-S, D-A
        float yawDelta{}, pitchDelta{};     // radians since the last update
        bool jump{}, light{}, throwOrb{};   // key-down edges, without auto-repeat
    };
    struct Orb {
        Vec position{}, velocity{}, color{};
    };
    struct State {
        Vec feet{}, camera{};
        float yaw{primal::math::half_pi}, pitch{-.16f}, facing{primal::math::half_pi};
        float speed{};
        bool grounded{true};
        int lamp{1}, health{100}, mana{100}, orbCount{};
        std::array<Orb, kMaxOrbs> orbs{};
    };

    void AddMesh(std::shared_ptr<const graphics::ray_geometry::MeshBLAS> mesh);
    bool Start(u32 seed);
    // Called per orb per physics step. Return true to apply the proposed
    // contact separation and post-impact velocity in world coordinates.
    using ClothContact = std::function<bool(Vec& position, Vec& velocity, float radius)>;
    void Update(float seconds, const Input& input, const ClothContact& cloth = {});
    const State& GetState() const { return state_; }

private:
    struct Hit {
        float fraction{1};
        Vec normal{};
    };
    // A vertical segment swept with a spherical radius. A sphere has span=0.
    Hit Sweep(Vec bottom, float span, float radius, Vec delta) const;
    bool Move(Vec& bottom, float span, float radius, Vec& velocity) const;
    void AimCamera();
    void Throw();
    void Step(Vec intent, const ClothContact& cloth);
    void SolveOrbContacts(Vec playerVelocity, const ClothContact& cloth);

    std::vector<std::shared_ptr<const graphics::ray_geometry::MeshBLAS>> meshes_;
    State state_;
    Vec floorMin_{}, floorMax_{};
    std::array<bool, kMaxOrbs> clearedPlayer_{};
    double accumulator_{};
    float verticalSpeed_{}, aimPitch_{};
    u32 random_{};
};
}
