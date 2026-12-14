// SB2 R01 lite: DeformationFrame expand, AABB, 32B pack, replay round-trip.
#include "Simulation/SoftBodyDeformFrame.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace primal;
using namespace primal::simulation;

static int g_fails = 0;

#define CHECK(cond) do { \
    if (!(cond)) { \
        std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        ++g_fails; \
    } \
} while (0)

static void make_flat_quad(std::vector<f32>& pos, std::vector<u32>& tri, std::vector<f32>& uv)
{
    // Unit square in XY at z=0: 2×2 verts.
    pos = {
        0.f, 0.f, 0.f,
        1.f, 0.f, 0.f,
        0.f, 1.f, 0.f,
        1.f, 1.f, 0.f,
    };
    tri = { 0, 1, 2, 1, 3, 2 };
    uv = {
        0.f, 0.f,
        1.f, 0.f,
        0.f, 1.f,
        1.f, 1.f,
    };
}

static void test_r01_roundtrip()
{
    std::vector<f32> pos, uv;
    std::vector<u32> tri;
    make_flat_quad(pos, tri, uv);

    soft_deform_frame frame{};
    CHECK(soft_deform_build(pos.data(), 4, tri.data(), 2, uv.data(), frame) == soft_deform_error::ok);
    frame.soft_id = 42;
    frame.step = 7;
    soft_deform_pack(frame); // refresh pack after meta

    // AABB contains all points.
    for (u32 i = 0; i < 4; ++i) {
        CHECK(pos[i * 3 + 0] >= frame.aabb_min_m.x - 1e-6f);
        CHECK(pos[i * 3 + 1] >= frame.aabb_min_m.y - 1e-6f);
        CHECK(pos[i * 3 + 2] >= frame.aabb_min_m.z - 1e-6f);
        CHECK(pos[i * 3 + 0] <= frame.aabb_max_m.x + 1e-6f);
        CHECK(pos[i * 3 + 1] <= frame.aabb_max_m.y + 1e-6f);
        CHECK(pos[i * 3 + 2] <= frame.aabb_max_m.z + 1e-6f);
    }

    // Flat XY quad normals should point +Z.
    for (u32 i = 0; i < 4; ++i) {
        CHECK(std::fabs(frame.normals_xyz[i * 3 + 2] - 1.f) < 0.05f);
    }

    // UV unchanged.
    for (u32 i = 0; i < 8; ++i) CHECK(std::fabs(frame.uvs[i] - uv[i]) < 1e-6f);

    std::vector<u8> blob;
    CHECK(soft_deform_encode_replay(frame, blob) == soft_deform_error::ok);

    soft_deform_frame back{};
    CHECK(soft_deform_decode_replay(blob.data(), u32(blob.size()), back) == soft_deform_error::ok);
    CHECK(back.soft_id == 42);
    CHECK(back.step == 7);
    CHECK(back.vertex_count == 4);
    CHECK(back.triangle_count == 2);
    CHECK(back.packed.size() == 4);

    // Position bytes exact after pack/unpack of floats.
    for (u32 i = 0; i < 12; ++i) CHECK(std::fabs(back.positions_xyz[i] - pos[i]) < 1e-6f);
    for (u32 i = 0; i < 6; ++i) CHECK(back.triangles[i] == tri[i]);
    for (u32 i = 0; i < 8; ++i) CHECK(std::fabs(back.uvs[i] - uv[i]) < 1e-6f);

    // Packed payload bit-identical.
    CHECK(back.packed.size() == frame.packed.size());
    CHECK(std::memcmp(back.packed.data(), frame.packed.data(),
                      frame.packed.size() * sizeof(soft_packed_vertex32)) == 0);

    // Bad magic fails.
    blob[0] ^= 0xff;
    soft_deform_frame bad{};
    CHECK(soft_deform_decode_replay(blob.data(), u32(blob.size()), bad) == soft_deform_error::bad_magic);
}

static void test_uv_seam_weld_map()
{
    // Two display verts share one sim vertex (UV seam); positions must match ≤0.1 mm.
    // Sim: 3 verts forming one triangle. Display: 4 verts — seam duplicates sim v1.
    const f32 sim[] = {
        0.f, 0.f, 0.f,
        1.f, 0.f, 0.f,
        0.f, 1.f, 0.f,
    };
    const u32 map[] = { 0, 1, 2, 1 }; // display v3 welds to sim v1
    const f32 uv[] = {
        0.f, 0.f,
        0.5f, 0.f,
        0.f, 1.f,
        1.f, 0.f, // other UV island for same sim point
    };
    const u32 tri[] = { 0, 1, 2, 0, 3, 2 };

    soft_deform_frame frame{};
    CHECK(soft_deform_expand_from_sim(sim, 3, map, 4, tri, 2, uv, frame) == soft_deform_error::ok);
    const f32 dx = frame.positions_xyz[1 * 3 + 0] - frame.positions_xyz[3 * 3 + 0];
    const f32 dy = frame.positions_xyz[1 * 3 + 1] - frame.positions_xyz[3 * 3 + 1];
    const f32 dz = frame.positions_xyz[1 * 3 + 2] - frame.positions_xyz[3 * 3 + 2];
    CHECK(std::sqrt(dx * dx + dy * dy + dz * dz) <= 0.0001f);
    CHECK(std::fabs(frame.uvs[1 * 2 + 0] - 0.5f) < 1e-6f);
    CHECK(std::fabs(frame.uvs[3 * 2 + 0] - 1.f) < 1e-6f); // UV differs across seam
}

static void test_synthetic_bend()
{
    // Three-frame bend: flat → fold → recover (positions only).
    std::vector<f32> pos, uv;
    std::vector<u32> tri;
    make_flat_quad(pos, tri, uv);

    soft_deform_frame flat{};
    CHECK(soft_deform_build(pos.data(), 4, tri.data(), 2, uv.data(), flat) == soft_deform_error::ok);

    std::vector<f32> bent = pos;
    bent[2 * 3 + 2] = 0.2f; // lift v2
    bent[3 * 3 + 2] = 0.2f; // lift v3
    soft_deform_frame fold{};
    CHECK(soft_deform_build(bent.data(), 4, tri.data(), 2, uv.data(), fold) == soft_deform_error::ok);
    CHECK(fold.aabb_max_m.z > flat.aabb_max_m.z + 0.1f);

    soft_deform_frame recover{};
    CHECK(soft_deform_build(pos.data(), 4, tri.data(), 2, uv.data(), recover) == soft_deform_error::ok);
    for (u32 i = 0; i < 12; ++i)
        CHECK(std::fabs(recover.positions_xyz[i] - flat.positions_xyz[i]) < 1e-6f);
}

int main()
{
    test_r01_roundtrip();
    test_uv_seam_weld_map();
    test_synthetic_bend();
    if (g_fails) {
        std::printf("TestSoftBodyDeformFrame FAILED (%d)\n", g_fails);
        return 1;
    }
    std::printf("TestSoftBodyDeformFrame PASSED\n");
    return 0;
}
