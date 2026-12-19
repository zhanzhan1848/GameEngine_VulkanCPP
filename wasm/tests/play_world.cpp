// CPU-only. No GPU, browser or published scene assets are required.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "EngineTest/IntegrationTests/DawnPlayWorld.h"
#include "Engine/Graphics/Utilities/GeometryFirstHit.h"

#include <cassert>
#include <cmath>
#include <cstdio>

using World = primal::tests::dawn_sponza::DawnPlayWorld;
using primal::math::v3;
using primal::utl::vector;
using primal::graphics::ray_geometry::MeshBLAS;
constexpr float frame = 1.f / 60;

static void Add(World& world, const vector<v3>& points, const vector<u32>& indices) {
    primal::graphics::utl::BVH bvh;
    auto mesh = std::make_shared<MeshBLAS>();
    bvh.Build(points, indices);
    bvh.Export(mesh->nodes, mesh->triangles);
    world.AddMesh(mesh);
}

static void Quad(World& world, v3 origin, v3 a, v3 b) {
    const v3 points[]{origin, origin + a, origin + b, origin + a + b};
    const u32 indices[]{0, 1, 2, 2, 1, 3};
    Add(world, vector<v3>(points, points + 4), vector<u32>(indices, indices + 6));
}

static void Run(World& world, int frames, World::Input input = {}) {
    for (int i = 0; i < frames; ++i) world.Update(frame, input);
}

static void Controls() {
    World world;
    assert(!world.Start(0));
    Quad(world, v3{-8, 0, -8}, v3{16, 0, 0}, v3{0, 0, 16});
    assert(world.Start(11));
    const auto& s = world.GetState();
    assert(s.feet.x == 0 && s.feet.z == 0 && s.grounded);
    assert(s.camera.x < -2 && s.camera.z > 0 && s.camera.y > 1.5f);
    assert(s.lamp == 1 && s.health == 100 && s.mana == 100);
    for (int level : {2, 0, 1}) {
        world.Update(.1f, {.light = true});
        assert(s.lamp == level);
    }
    Run(world, 60, {.forward = 1, .right = 1});
    assert(std::abs(std::hypot(s.feet.x, s.feet.z) - 2.4f) < .01f);
    assert(std::abs(s.feet.x - s.feet.z) < .001f);
    assert(world.Start(11));
    world.Update(0, {.yawDelta = -primal::math::half_pi});
    Run(world, 60, {.forward = 1});
    assert(std::abs(s.feet.x) < .01f && std::abs(s.feet.z - 2.4f) < .01f);
    world.Update(frame, {.jump = true});
    assert(!s.grounded && s.feet.y > 0);
    Run(world, 24);
    assert(s.feet.y > .9f);
    world.Update(frame, {.jump = true}); // no mid-air extra jump
    Run(world, 34);
    assert(s.grounded && std::abs(s.feet.y) < .001f);
    Run(world, 220, {.forward = 1});
    assert(std::abs(s.feet.z - (8 - World::kRadius)) < .001f);
    Run(world, 450, {.forward = -1});
    assert(s.camera.y > World::kHeight && s.camera.z > -8);
    assert(std::cos(s.pitch) > 0);
    assert(std::abs(s.camera.y + (s.feet.z - s.camera.z) * std::tan(s.pitch) - 1.22f) < .001f);
    Run(world, 100, {.forward = 1});
    assert(std::abs(s.pitch + .16f) < .001f); // collision lift releases without changing aim
}

static void ProjectileContacts() {
    World world;
    Quad(world, v3{-10, 0, -5}, v3{20, 0, 0}, v3{0, 0, 10});
    assert(world.Start(82));
    const auto& s = world.GetState();
    world.Update(0, {.throwOrb = true});
    world.Update(0, {.throwOrb = true});
    Run(world, 1);
    assert(std::abs(s.orbs[0].position.z - s.orbs[1].position.z) > .23f);
    assert(world.Start(82));
    world.Update(frame, {.throwOrb = true});
    bool falling = false, bounced = false;
    for (int i = 0; i < 480; ++i) {
        world.Update(frame, {});
        const auto& orb = s.orbs[0];
        assert(orb.position.y >= World::kOrbRadius - .001f);
        assert(orb.position.x < 10 - World::kOrbRadius + .001f);
        falling |= orb.velocity.y < -1;
        bounced |= falling && orb.velocity.y > 1;
    }
    assert(bounced && s.orbs[0].position.y < World::kOrbRadius + .001f);
}

static void DrapeResponse() {
    World world;
    Quad(world, v3{-5, 0, -5}, v3{10, 0, 0}, v3{0, 0, 10});
    Quad(world, v3{2, 0, -5}, v3{0, 4, 0}, v3{0, 0, 10});
    assert(world.Start(32));
    const auto& orb = world.GetState().orbs[0];
    int contacts = 0;
    world.Update(frame, {.throwOrb = true}, [&](v3& position, v3& velocity, float radius) {
        assert(radius == World::kOrbRadius);
        if (++contacts > 1) return false;
        position.x = .6f;
        velocity = v3{-1, 0, 0};
        return true;
    });
    assert(contacts == 2 && orb.velocity.x == -1);
    assert(std::abs(orb.position.x - (.6f - frame / 2)) < .0001f);
    world.Update(frame / 2, {}, [](v3& position, v3& velocity, float) {
        position.x = 3;
        velocity.x = 2;
        return true;
    });
    assert(std::abs(orb.position.x - (2 - World::kOrbRadius)) < .001f && orb.velocity.x <= 0);
    world.Update(frame / 2, {}, [](v3& position, v3& velocity, float) {
        position.y = -1;
        velocity.y = -3;
        return true;
    });
    assert(orb.position.y >= World::kOrbRadius - .001f && orb.velocity.y >= 0);
}

static void ObstaclesAndOrbs() {
    World world;
    Quad(world, v3{-5, 0, -5}, v3{10, 0, 0}, v3{0, 0, 10});
    // Two-sided thin obstacles, one behind the camera boom and one ahead.
    for (float x : {-1.f, 2.f})
        Quad(world, v3{x, 0, -5}, v3{0, 4, 0}, v3{0, 0, 10});
    assert(world.Start(117));
    const auto& s = world.GetState();
    assert(s.camera.x > -1 && s.camera.x < -.6f);
    assert(std::cos(s.pitch) > 0);
    assert(std::abs(s.camera.y + (s.feet.x - s.camera.x) * std::tan(s.pitch) - 1.22f) < .001f);
    for (int i = 0; i < 6; ++i) {
        world.Update(frame, {.throwOrb = true});
        Run(world, 9);
        assert(s.orbCount == std::min(i + 1, 5) && s.mana == 100 - 20 * s.orbCount);
    }
    assert(s.orbs[0].color.x != s.orbs[1].color.x || s.orbs[0].color.y != s.orbs[1].color.y ||
           s.orbs[0].color.z != s.orbs[1].color.z);
    bool bounced = false;
    for (int f = 0; f < 360; ++f) {
        world.Update(frame, {});
        for (auto& orb : s.orbs) {
            assert(orb.position.y >= World::kOrbRadius - .001f);
            assert(orb.position.x <= 2 - World::kOrbRadius + .001f);
            assert(orb.position.x >= -1 + World::kOrbRadius - .001f);
            assert(std::abs(orb.position.z) < 5);
            bounced |= orb.velocity.y > .5f;
        }
    }
    assert(bounced);
    assert(world.Start(117));
    Run(world, 120, {.forward = 1});
    assert(std::abs(s.feet.x - (2 - World::kRadius)) < .001f);
    world.Update(frame, {.throwOrb = true}); // wall closer than arm's length
    assert(s.orbs[0].position.x <= 2 - World::kOrbRadius + .001f);
    Run(world, 60, {.forward = 1, .right = 1});
    assert(s.feet.x < 1.601f && s.feet.z > 1.6f);
}

// Optional local test. play_world_sponza.py supplies the verified model's
// original vertices and indices, excluding the separately simulated curtains.
static void Sponza() {
    World world;
    u32 counts[3];
    while (std::fread(counts, sizeof(u32), 3, stdin) == 3) {
        assert(counts[2] == 2 || counts[2] == 4);
        vector<v3> points(counts[0]);
        vector<u32> indices(counts[1]);
        for (auto& point : points) assert(std::fread(&point, sizeof(float), 3, stdin) == 3);
        for (auto& index : indices) assert(std::fread(&index, counts[2], 1, stdin) == 1);
        Add(world, points, indices);
    }
    const auto& s = world.GetState();
    for (float direction : {1.f, -1.f}) {
        assert(world.Start(7));
        assert(std::abs(s.feet.y + .025062f) < .0001f);
        Run(world, direction > 0 ? 50 : 70, {.right = direction});
        std::printf("Curtain contact at (%.3f, %.3f, %.3f)\n", s.feet.x, s.feet.y, s.feet.z);
        assert(std::abs(s.feet.z - (direction > 0 ? 2.f : -2.8f)) < .05f);
        Run(world, 180, {.right = direction});
        assert(s.feet.z < 5.35f && s.feet.z > -6.05f && s.feet.y > -.026f);
        assert(world.Start(7));
        Run(world, 450, {.forward = direction});
        assert(std::abs(s.feet.x) > 10 && s.feet.x > -13.9f && s.feet.x < 12.63f);
    }
    assert(world.Start(7));
    Run(world, 30, {.forward = 1});
    Run(world, 90, {.right = 1});
    assert(s.feet.z < 1.4f); // first vase and stone column
}

int main(int argc, char**) {
    Controls();
    ProjectileContacts();
    DrapeResponse();
    ObstaclesAndOrbs();
    if (argc > 1) Sponza();
    std::puts("DawnPlayWorld passed");
}
