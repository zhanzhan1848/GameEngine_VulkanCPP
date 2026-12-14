// SB1 L01/L02 lite + K07 ray-through-cloth.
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
    std::printf("TestSoftBodyLifecycle skipped (PRIMAL_ENABLE_SOFT_BODY=0)\n");
    return 0;
}
#else

static soft_cooked_cloth make_sheet()
{
    soft_cloth_cook_desc cook{};
    cook.nx = 5; cook.ny = 5;
    cook.width_m = 0.4f; cook.height_m = 0.4f;
    cook.area_density_kg_m2 = 0.3f;
    cook.rest_plane = 0;
    cook.origin_x = -0.2f; cook.origin_y = 1.f; cook.origin_z = 0.f;
    std::vector<u32> fixed;
    for (u32 x = 0; x < 5; ++x) fixed.push_back(4 * 5 + x);
    cook.fixed_vertices = fixed.data();
    cook.fixed_count = u32(fixed.size());
    soft_cooked_cloth mesh{};
    CHECK(soft_cook_cloth(cook, mesh) == soft_cook_error::ok);
    return mesh;
}

static void test_l01_lifecycle()
{
    soft_cooked_cloth mesh = make_sheet();
    soft_cloth_create_desc create{};
    create.cooked = &mesh;
    create.update_com_position = false;

    soft_id id{};
    CHECK(soft_create_cloth(create, id) == soft_result::ok);
    const u64 first = id.value;

    set_running(true);
    for (int i = 0; i < 10; ++i) step_once();
    soft_state st{};
    CHECK(soft_get_state(id, st) == soft_result::ok);
    CHECK(st.completed_step == 10u);
    const u64 epoch0 = st.reset_epoch;

    CHECK(soft_reset(id, nullptr) == soft_result::ok);
    CHECK(soft_get_state(id, st) == soft_result::ok);
    CHECK(st.reset_epoch == epoch0 + 1);
    CHECK(st.completed_step == 0u);
    CHECK(id.value == first); // same handle slot after reset

    CHECK(soft_remove(id) == soft_result::ok);
    CHECK(soft_get_state(id, st) == soft_result::stale_handle);
    CHECK(soft_remove(id) == soft_result::stale_handle);
    CHECK(soft_reset(id, nullptr) == soft_result::stale_handle);

    // Slot reuse: new create gets a new id; old id stays stale.
    soft_id id2{};
    CHECK(soft_create_cloth(create, id2) == soft_result::ok);
    CHECK(id2.value != first);
    CHECK(soft_get_state(id, st) == soft_result::stale_handle);
    soft_remove(id2);

    // Rapid create/remove stress
    for (int i = 0; i < 100; ++i) {
        soft_id tmp{};
        CHECK(soft_create_cloth(create, tmp) == soft_result::ok);
        CHECK(soft_remove(tmp) == soft_result::ok);
    }
}

static void test_k07_ray_through_cloth()
{
    // Floor at y=0, cloth above; legacy ray must hit floor through cloth.
    body_desc floor{};
    floor.s = body_desc::shape::box;
    floor.m = body_desc::mode::static_body;
    floor.half_extents = math::v3{ 5.f, 0.05f, 5.f };
    floor.position = math::v3{ 0.f, -0.05f, 0.f };
    floor.layer = layers::kStatic;
    const u64 floor_id = body_create(floor);
    CHECK(floor_id != 0);

    soft_cooked_cloth mesh = make_sheet();
    soft_cloth_create_desc create{};
    create.cooked = &mesh;
    create.update_com_position = false;
    soft_id cloth{};
    CHECK(soft_create_cloth(create, cloth) == soft_result::ok);

    math::v3 hit{}, n{};
    const bool ok = raycast(math::v3{ 0.f, 3.f, 0.f }, math::v3{ 0.f, -1.f, 0.f }, 10.f, hit, n);
    CHECK(ok);
    CHECK(std::fabs(hit.y) < 0.15f); // near floor plane
    CHECK(n.y > 0.5f);

    soft_remove(cloth);
    body_remove(floor_id);
}

int main()
{
    settings s{};
    s.max_worker_threads = 0;
    CHECK(initialize(s));
    test_l01_lifecycle();
    test_k07_ray_through_cloth();
    shutdown();

    // After shutdown, create must fail.
    soft_id id{};
    soft_cooked_cloth mesh = make_sheet();
    soft_cloth_create_desc create{};
    create.cooked = &mesh;
    CHECK(soft_create_cloth(create, id) == soft_result::unavailable);

    if (g_fails) {
        std::printf("TestSoftBodyLifecycle FAILED (%d)\n", g_fails);
        return 1;
    }
    std::printf("TestSoftBodyLifecycle PASSED\n");
    return 0;
}
#endif
