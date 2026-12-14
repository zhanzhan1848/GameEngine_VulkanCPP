// SB1: cloth create/step/snapshot — F0 freefall (K02 lite) + F1 anchors (K03 lite).
#include "Simulation/SimulationAPI.h"
#include "Simulation/SoftBodyCook.h"

#include <cmath>
#include <cstdio>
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

#if !defined(PRIMAL_ENABLE_SOFT_BODY) || !PRIMAL_ENABLE_SOFT_BODY
int main()
{
    std::printf("TestSoftBodyWorld skipped (PRIMAL_ENABLE_SOFT_BODY=0)\n");
    return 0;
}
#else

static f32 centroid_y(soft_id id)
{
    u32 n = 0;
    CHECK(soft_copy_positions(id, nullptr, 0, &n) == soft_result::ok);
    std::vector<f32> xyz(n * 3u);
    CHECK(soft_copy_positions(id, xyz.data(), n, &n) == soft_result::ok);
    f32 y = 0.f;
    for (u32 i = 0; i < n; ++i) y += xyz[i * 3 + 1];
    return y / f32(n);
}

static void test_f0_freefall()
{
    soft_cloth_cook_desc cook{};
    cook.nx = 3; cook.ny = 3;
    cook.width_m = 0.2f; cook.height_m = 0.2f;
    cook.area_density_kg_m2 = 0.3f;
    cook.rest_plane = 1;
    cook.origin_x = -0.1f; cook.origin_y = 8.f; cook.origin_z = -0.1f;

    soft_cooked_cloth mesh{};
    CHECK(soft_cook_cloth(cook, mesh) == soft_cook_error::ok);

    soft_cloth_create_desc create{};
    create.cooked = &mesh;
    create.damping_per_s = 0.f;
    create.iterations = 5;
    create.update_com_position = true;
    soft_id id{};
    CHECK(soft_create_cloth(create, id) == soft_result::ok);
    CHECK(id.value != 0);

    const f32 y0 = centroid_y(id);
    set_running(true);
    for (int i = 0; i < 60; ++i) step_once();
    const f32 y60 = centroid_y(id);

    // Independent semi-implicit: δ=h/iter, n=steps*iter, y=8-9.81 δ² n(n+1)/2
    constexpr f32 h = 1.f / 60.f;
    constexpr f32 delta = h / 5.f;
    constexpr int n = 60 * 5;
    const f32 y_ref = 8.f - 9.81f * delta * delta * f32(n) * f32(n + 1) / 2.f;
    CHECK(std::fabs(y60 - y_ref) < 0.05f); // 50 mm provisional; K02 freezes ≤2 mm after calibration
    CHECK(y60 < y0 - 0.1f);

    soft_state st{};
    CHECK(soft_get_state(id, st) == soft_result::ok);
    CHECK(st.completed_step == 60u);
    CHECK(soft_remove(id) == soft_result::ok);
    CHECK(soft_remove(id) == soft_result::stale_handle);
}

static void test_f1_anchors()
{
    soft_cloth_cook_desc cook{};
    cook.nx = 33; cook.ny = 25;
    cook.width_m = 1.6f; cook.height_m = 1.2f;
    cook.area_density_kg_m2 = 0.3f;
    cook.rest_plane = 0;
    cook.origin_x = -0.8f; cook.origin_y = 0.8f; cook.origin_z = 0.f;

    std::vector<u32> fixed;
    for (u32 x = 0; x < 33; ++x) fixed.push_back((25 - 1) * 33 + x); // top row
    cook.fixed_vertices = fixed.data();
    cook.fixed_count = u32(fixed.size());

    soft_cooked_cloth mesh{};
    CHECK(soft_cook_cloth(cook, mesh) == soft_cook_error::ok);

    soft_cloth_create_desc create{};
    create.cooked = &mesh;
    create.damping_per_s = 0.1f;
    create.iterations = 5;
    create.vertex_radius_m = 0.005f;
    create.update_com_position = false;
    soft_id id{};
    CHECK(soft_create_cloth(create, id) == soft_result::ok);

    u32 n = 0;
    soft_copy_positions(id, nullptr, 0, &n);
    std::vector<f32> xyz0(n * 3u), xyz1(n * 3u);
    soft_copy_positions(id, xyz0.data(), n, &n);

    set_running(true);
    for (int i = 0; i < 60; ++i) step_once();
    soft_copy_positions(id, xyz1.data(), n, &n);

    f32 max_anchor_err = 0.f;
    for (u32 x = 0; x < 33; ++x) {
        const u32 vi = (25 - 1) * 33 + x;
        const f32 dx = xyz1[vi * 3 + 0] - xyz0[vi * 3 + 0];
        const f32 dy = xyz1[vi * 3 + 1] - xyz0[vi * 3 + 1];
        const f32 dz = xyz1[vi * 3 + 2] - xyz0[vi * 3 + 2];
        max_anchor_err = std::max(max_anchor_err, std::sqrt(dx * dx + dy * dy + dz * dz));
    }
    CHECK(max_anchor_err < 0.001f); // ≤1 mm provisional; K03 freezes ≤0.1 mm

    // Free hem should drop under gravity.
    f32 hem0 = 0.f, hem1 = 0.f;
    for (u32 x = 0; x < 33; ++x) {
        hem0 += xyz0[x * 3 + 1];
        hem1 += xyz1[x * 3 + 1];
    }
    hem0 /= 33.f; hem1 /= 33.f;
    CHECK(hem1 < hem0 - 0.01f);

    CHECK(soft_set_wind_world_mps(id, math::v3{ 0.f, 0.f, 3.f }) == soft_result::ok);
    for (int i = 0; i < 60; ++i) step_once();
    soft_copy_positions(id, xyz1.data(), n, &n);
    f32 hem_z = 0.f;
    for (u32 x = 0; x < 33; ++x) hem_z += xyz1[x * 3 + 2];
    hem_z /= 33.f;
    CHECK(hem_z > 0.01f); // wind +Z displaces hem

    soft_remove(id);
}

int main()
{
    settings s{};
    s.max_worker_threads = 0;
    s.fixed_dt = 1.f / 60.f;
    CHECK(initialize(s));
    CHECK(soft_capabilities().flags & 1u);

    test_f0_freefall();
    test_f1_anchors();

    shutdown();
    if (g_fails) {
        std::printf("TestSoftBodyWorld FAILED (%d)\n", g_fails);
        return 1;
    }
    std::printf("TestSoftBodyWorld PASSED\n");
    return 0;
}
#endif
