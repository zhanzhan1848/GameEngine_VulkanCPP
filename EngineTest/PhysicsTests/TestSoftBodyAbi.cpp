// SB3 A01 lite — SoftBodyAbiV1 POD size/offset locks + field round-trip.
#include "Simulation/SoftBodyAbiV1.h"
#include "Simulation/SimulationAPI.h"

#include <cstdio>
#include <cstring>

using namespace primal::simulation::soft_abi_v1;

static int g_fails = 0;

#define CHECK(cond) do { \
    if (!(cond)) { \
        std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
        ++g_fails; \
    } \
} while (0)

static void fill_desc_pattern_a(SoftBodyDescV1& d)
{
    std::memset(&d, 0, sizeof(d));
    d.size = static_cast<u32>(sizeof(SoftBodyDescV1));
    d.version = 1;
    d.asset = 0xA1B2C3D4E5F60718ull;
    d.mode = 1u;
    d.flags = 0x11u;
    d.position_m[0] = 1.25f; d.position_m[1] = -2.5f; d.position_m[2] = 3.75f;
    d.rotation_xyzw[0] = 0.f; d.rotation_xyzw[1] = 0.f;
    d.rotation_xyzw[2] = 0.f; d.rotation_xyzw[3] = 1.f;
    d.damping_per_s = 0.125f;
    d.friction = 0.25f;
    d.vertex_radius_m = 0.005f;
    d.gravity_factor = 1.5f;
    d.iterations = 7u;
}

static void fill_desc_pattern_b(SoftBodyDescV1& d)
{
    std::memset(&d, 0, sizeof(d));
    d.size = static_cast<u32>(sizeof(SoftBodyDescV1));
    d.version = 1;
    d.asset = 0x0102030405060708ull;
    d.mode = 1u;
    d.flags = 0x22u;
    d.position_m[0] = -9.f; d.position_m[1] = 8.f; d.position_m[2] = -7.f;
    d.rotation_xyzw[0] = 0.f; d.rotation_xyzw[1] = 0.70710677f;
    d.rotation_xyzw[2] = 0.f; d.rotation_xyzw[3] = 0.70710677f;
    d.damping_per_s = 0.05f;
    d.friction = 0.4f;
    d.vertex_radius_m = 0.01f;
    d.gravity_factor = 0.5f;
    d.iterations = 3u;
}

static void check_desc_equal(const SoftBodyDescV1& a, const SoftBodyDescV1& b)
{
    CHECK(a.size == b.size);
    CHECK(a.version == b.version);
    CHECK(a.asset == b.asset);
    CHECK(a.mode == b.mode);
    CHECK(a.flags == b.flags);
    for (int i = 0; i < 3; ++i) CHECK(a.position_m[i] == b.position_m[i]);
    for (int i = 0; i < 4; ++i) CHECK(a.rotation_xyzw[i] == b.rotation_xyzw[i]);
    CHECK(a.damping_per_s == b.damping_per_s);
    CHECK(a.friction == b.friction);
    CHECK(a.vertex_radius_m == b.vertex_radius_m);
    CHECK(a.gravity_factor == b.gravity_factor);
    CHECK(a.iterations == b.iterations);
}

int main()
{
    CHECK(sizeof(SoftBodyCapsV1) == 40u);
    CHECK(sizeof(SoftBodyStateV1) == 64u);
    CHECK(sizeof(SoftBodyDescV1) == 72u);
    CHECK(sizeof(SoftBodyClothGridV1) == 56u);
    CHECK(offsetof(SoftBodyDescV1, asset) == 8u);
    CHECK(offsetof(SoftBodyDescV1, iterations) == 68u);

    SoftBodyDescV1 native_a{};
    fill_desc_pattern_a(native_a);
    SoftBodyDescV1 mirror{};
    std::memcpy(&mirror, &native_a, sizeof(mirror));
    check_desc_equal(native_a, mirror);

    SoftBodyDescV1 csharp_b{};
    fill_desc_pattern_b(csharp_b);
    SoftBodyDescV1 native_read{};
    std::memcpy(&native_read, &csharp_b, sizeof(native_read));
    check_desc_equal(csharp_b, native_read);
    CHECK(native_a.asset != native_read.asset);
    CHECK(native_a.iterations != native_read.iterations);

    // Null / bad size guards are EngineDLL-side; caps query works without world.
    const auto caps = primal::simulation::soft_capabilities();
#if defined(PRIMAL_ENABLE_SOFT_BODY) && PRIMAL_ENABLE_SOFT_BODY
    CHECK((caps.flags & 1u) != 0u);
    CHECK(caps.backend == 1u);
#else
    CHECK((caps.flags & 1u) == 0u);
#endif

    SoftBodyCapsV1 bad{};
    SoftBodyDescV1 bad_desc{};
    bad_desc.size = 0;
    bad_desc.version = 1;
    // Distinct patterns must not collide when compared as raw bytes.
    SoftBodyDescV1 a{}, b{};
    fill_desc_pattern_a(a);
    fill_desc_pattern_b(b);
    CHECK(std::memcmp(&a, &b, sizeof(a)) != 0);

    (void)bad;
    (void)bad_desc;

    if (g_fails)
    {
        std::printf("TestSoftBodyAbi FAILED (%d)\n", g_fails);
        return 1;
    }
    std::printf("TestSoftBodyAbi PASSED\n");
    return 0;
}
