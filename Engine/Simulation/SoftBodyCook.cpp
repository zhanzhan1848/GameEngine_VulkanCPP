#include "SoftBodyCook.h"

#include <cmath>
#include <cstring>

namespace primal::simulation {
namespace {

bool finite3(f32 x, f32 y, f32 z)
{
    return std::isfinite(x) && std::isfinite(y) && std::isfinite(z);
}

soft_cook_error fail(soft_cook_error code, soft_cook_issue* issue, u32 vert, u32 face)
{
    if (issue) {
        issue->code = code;
        issue->source_vertex = vert;
        issue->source_face = face;
    }
    return code;
}

void fill_rest_grid(const soft_cloth_cook_desc& desc, std::vector<f32>& positions)
{
    const f32 sx = desc.width_m / f32(desc.nx - 1);
    const f32 sy = desc.height_m / f32(desc.ny - 1);
    positions.resize(size_t(desc.nx) * size_t(desc.ny) * 3u);
    for (u32 j = 0; j < desc.ny; ++j) {
        for (u32 i = 0; i < desc.nx; ++i) {
            const size_t idx = (size_t(j) * desc.nx + i) * 3u;
            if (desc.rest_plane == 1) {
                // XZ net
                positions[idx + 0] = desc.origin_x + f32(i) * sx;
                positions[idx + 1] = desc.origin_y;
                positions[idx + 2] = desc.origin_z + f32(j) * sy;
            } else {
                // XY hanging sheet
                positions[idx + 0] = desc.origin_x + f32(i) * sx;
                positions[idx + 1] = desc.origin_y + f32(j) * sy;
                positions[idx + 2] = desc.origin_z;
            }
        }
    }
}

void fill_diagonal_triangles(u32 nx, u32 ny, std::vector<u32>& tris)
{
    tris.clear();
    tris.reserve(size_t(nx - 1) * size_t(ny - 1) * 6u);
    for (u32 y = 0; y + 1 < ny; ++y) {
        for (u32 x = 0; x + 1 < nx; ++x) {
            const u32 i00 = y * nx + x;
            const u32 i10 = i00 + 1;
            const u32 i01 = i00 + nx;
            const u32 i11 = i01 + 1;
            tris.push_back(i00); tris.push_back(i10); tris.push_back(i11);
            tris.push_back(i00); tris.push_back(i11); tris.push_back(i01);
        }
    }
}

} // namespace

soft_cook_error soft_cook_cloth(const soft_cloth_cook_desc& desc,
                                soft_cooked_cloth& out,
                                soft_cook_issue* issue)
{
    out = soft_cooked_cloth{};
    if (issue) {
        *issue = soft_cook_issue{};
    }

    if (desc.nx < 2 || desc.ny < 2) {
        return fail(soft_cook_error::invalid_argument, issue, ~0u, ~0u);
    }
    if (!(desc.width_m > 0.f) || !(desc.height_m > 0.f)) {
        return fail(soft_cook_error::zero_area, issue, ~0u, ~0u);
    }
    if (!(desc.area_density_kg_m2 > 0.f)) {
        return fail(soft_cook_error::zero_density, issue, ~0u, ~0u);
    }
    if (!(desc.uniform_scale > 0.f) || !std::isfinite(desc.uniform_scale)) {
        return fail(soft_cook_error::illegal_scale, issue, ~0u, ~0u);
    }

    std::vector<f32> positions;
    fill_rest_grid(desc, positions);

    const f32 scale = desc.uniform_scale;
    for (size_t i = 0; i < positions.size(); i += 3) {
        positions[i + 0] = (positions[i + 0] - desc.origin_x) * scale + desc.origin_x;
        positions[i + 1] = (positions[i + 1] - desc.origin_y) * scale + desc.origin_y;
        positions[i + 2] = (positions[i + 2] - desc.origin_z) * scale + desc.origin_z;
        if (!finite3(positions[i], positions[i + 1], positions[i + 2])) {
            return fail(soft_cook_error::non_finite, issue, u32(i / 3), ~0u);
        }
    }

    std::vector<u32> tris;
    fill_diagonal_triangles(desc.nx, desc.ny, tris);
    const u32 vc = desc.nx * desc.ny;
    const u32 tc = u32(tris.size() / 3);

    for (u32 f = 0; f < tc; ++f) {
        const u32 i0 = tris[f * 3 + 0];
        const u32 i1 = tris[f * 3 + 1];
        const u32 i2 = tris[f * 3 + 2];
        if (i0 >= vc || i1 >= vc || i2 >= vc) {
            return fail(soft_cook_error::bad_index, issue, ~0u, f);
        }
        const f32* p0 = &positions[size_t(i0) * 3];
        const f32* p1 = &positions[size_t(i1) * 3];
        const f32* p2 = &positions[size_t(i2) * 3];
        const f32 ax = p1[0] - p0[0], ay = p1[1] - p0[1], az = p1[2] - p0[2];
        const f32 bx = p2[0] - p0[0], by = p2[1] - p0[1], bz = p2[2] - p0[2];
        const f32 cx = ay * bz - az * by;
        const f32 cy = az * bx - ax * bz;
        const f32 cz = ax * by - ay * bx;
        const f32 area = 0.5f * std::sqrt(cx * cx + cy * cy + cz * cz);
        if (!(area > 0.f)) {
            return fail(soft_cook_error::zero_area, issue, i0, f);
        }
    }

    std::vector<f32> mass(vc, 0.f);
    for (u32 f = 0; f < tc; ++f) {
        const u32 i0 = tris[f * 3 + 0];
        const u32 i1 = tris[f * 3 + 1];
        const u32 i2 = tris[f * 3 + 2];
        const f32* p0 = &positions[size_t(i0) * 3];
        const f32* p1 = &positions[size_t(i1) * 3];
        const f32* p2 = &positions[size_t(i2) * 3];
        const f32 ax = p1[0] - p0[0], ay = p1[1] - p0[1], az = p1[2] - p0[2];
        const f32 bx = p2[0] - p0[0], by = p2[1] - p0[1], bz = p2[2] - p0[2];
        const f32 cx = ay * bz - az * by;
        const f32 cy = az * bx - ax * bz;
        const f32 cz = ax * by - ay * bx;
        const f32 area = 0.5f * std::sqrt(cx * cx + cy * cy + cz * cz);
        const f32 share = desc.area_density_kg_m2 * area / 3.f;
        mass[i0] += share;
        mass[i1] += share;
        mass[i2] += share;
    }

    std::vector<bool> fixed(vc, false);
    for (u32 i = 0; i < desc.fixed_count; ++i) {
        const u32 v = desc.fixed_vertices[i];
        if (v >= vc) {
            return fail(soft_cook_error::bad_index, issue, v, ~0u);
        }
        fixed[v] = true;
    }

    bool any_free = false;
    std::vector<f32> inv_mass(vc, 0.f);
    f32 total_mass = 0.f;
    for (u32 i = 0; i < vc; ++i) {
        total_mass += mass[i];
        if (fixed[i]) {
            inv_mass[i] = 0.f;
            continue;
        }
        if (!(mass[i] > 0.f) || !std::isfinite(mass[i])) {
            return fail(soft_cook_error::mass_underflow, issue, i, ~0u);
        }
        inv_mass[i] = 1.f / mass[i];
        any_free = true;
    }
    if (desc.fixed_count > 0 && !any_free) {
        return fail(soft_cook_error::all_fixed, issue, ~0u, ~0u);
    }

    out.vertex_count = vc;
    out.triangle_count = tc;
    out.rest_mass_kg = total_mass;
    out.positions_xyz_m = std::move(positions);
    out.triangles = std::move(tris);
    out.inv_mass = std::move(inv_mass);
    out.mass_kg = std::move(mass);
    return soft_cook_error::ok;
}

} // namespace primal::simulation
