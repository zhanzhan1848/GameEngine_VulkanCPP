// PfxCacheConvertVdb.cpp — vdb_converter 实体化（N4）：OpenVDB 只读子集 → .pgrid。
//
// 读取：openvdb::io::File（只读），Float Grid → 标量 SDF/密度场；
//       Vec3S Grid → 向量速度场。遍历 active voxels 写入 PGRD 紧凑布局。

#include "PfxCacheConvert.h"

#include <openvdb/openvdb.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string>
#include <vector>
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <process.h>
#else
#include <unistd.h>
#endif

namespace pfx_convert {

namespace {

using u32 = std::uint32_t;
using f32 = float;

std::string temporary_path(const char* path) {
    static std::atomic<unsigned long> sequence{ 0 };
#ifdef _WIN32
    const unsigned long process_id = (unsigned long)_getpid();
#else
    const unsigned long process_id = (unsigned long)getpid();
#endif
    return std::string(path) + ".tmp." + std::to_string(process_id) + "." +
           std::to_string(sequence.fetch_add(1, std::memory_order_relaxed));
}

bool replace_file(const std::string& temporary, const char* destination) {
#ifdef _WIN32
    return MoveFileExA(temporary.c_str(), destination, MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
#else
    return std::rename(temporary.c_str(), destination) == 0;
#endif
}

bool write_pgrid_file(const char* path, u32 kind, u32 nx, u32 ny, u32 nz,
                      float ox, float oy, float oz, float cell, float outside,
                      const std::vector<float>& data, std::string& err) {
    if (!path || !path[0]) { err = "empty pgrid output path"; return false; }
    if (nx == 0 || ny == 0 || nz == 0 || !std::isfinite(ox) || !std::isfinite(oy) ||
        !std::isfinite(oz) || !std::isfinite(cell) || cell <= 0.f || !std::isfinite(outside)) {
        err = "invalid pgrid dimensions or metadata";
        return false;
    }
    for (float value : data) {
        if (!std::isfinite(value)) { err = "pgrid contains non-finite value"; return false; }
    }
    const std::string temporary = temporary_path(path);
    FILE* f = std::fopen(temporary.c_str(), "wb");
    if (!f) {
        err = std::string("cannot write '") + temporary + "'";
        return false;
    }
    const u32 magic = 0x44524750u;   // "PGRD" 小端
    const u32 version = 1u;
    bool ok = std::fwrite(&magic, sizeof(u32), 1, f) == 1;
    ok = std::fwrite(&version, sizeof(u32), 1, f) == 1 && ok;
    ok = std::fwrite(&kind, sizeof(u32), 1, f) == 1 && ok;
    ok = std::fwrite(&nx, sizeof(u32), 1, f) == 1 && ok;
    ok = std::fwrite(&ny, sizeof(u32), 1, f) == 1 && ok;
    ok = std::fwrite(&nz, sizeof(u32), 1, f) == 1 && ok;
    const float origin[3] = { ox, oy, oz };
    ok = std::fwrite(origin, sizeof(f32), 3, f) == 3 && ok;
    ok = std::fwrite(&cell, sizeof(f32), 1, f) == 1 && ok;
    ok = std::fwrite(&outside, sizeof(f32), 1, f) == 1 && ok;
    ok = (data.empty() || std::fwrite(data.data(), sizeof(f32), data.size(), f) == data.size()) && ok;
    if (std::fflush(f) != 0) ok = false;
    if (std::fclose(f) != 0) ok = false;
    if (!ok) {
        std::remove(temporary.c_str()); err = "failed writing pgrid temporary file"; return false;
    }
    if (!replace_file(temporary, path)) {
        std::remove(temporary.c_str()); err = "failed replacing pgrid output"; return false;
    }
    return true;
}

template <class Grid>
bool uniform_axis_aligned_transform(const Grid& grid, openvdb::Vec3d& origin, double& cell) {
    const openvdb::Vec3d p000 = grid.indexToWorld(openvdb::Coord(0, 0, 0));
    const openvdb::Vec3d px = grid.indexToWorld(openvdb::Coord(1, 0, 0));
    const openvdb::Vec3d py = grid.indexToWorld(openvdb::Coord(0, 1, 0));
    const openvdb::Vec3d pz = grid.indexToWorld(openvdb::Coord(0, 0, 1));
    const double sx = px.x() - p000.x(), sy = py.y() - p000.y(), sz = pz.z() - p000.z();
    const double epsilon = std::max({ std::abs(sx), std::abs(sy), std::abs(sz), 1.0 }) * 1e-9;
    if (sx <= 0.0 || sy <= 0.0 || sz <= 0.0 || std::abs(sx - sy) > epsilon ||
        std::abs(sx - sz) > epsilon || std::abs(px.y() - p000.y()) > epsilon ||
        std::abs(px.z() - p000.z()) > epsilon || std::abs(py.x() - p000.x()) > epsilon ||
        std::abs(py.z() - p000.z()) > epsilon || std::abs(pz.x() - p000.x()) > epsilon ||
        std::abs(pz.y() - p000.y()) > epsilon) return false;
    origin = p000;
    cell = sx;
    return true;
}

} // namespace

bool make_test_vdb(const char* path, std::string& err);

// 测试辅助：写合成 VDB（FloatGrid 地面 SDF d=y + Vec3SGrid 常量上升风）
bool make_test_vdb(const char* path, std::string& err) {
    openvdb::initialize();
    openvdb::FloatGrid grid(0.0f);
    grid.setTransform(openvdb::math::Transform::createLinearTransform(0.25f));
    grid.setName("floor");
    auto acc = grid.getAccessor();
    for (int z = 0; z <= 7; ++z)
        for (int y = 0; y <= 15; ++y)
            for (int x = 0; x <= 7; ++x) {
                acc.setValue(openvdb::Coord(x, y, z), float(y) * 0.25f);
            }

    openvdb::Vec3SGrid wind(openvdb::Vec3f(0.f, 0.f, 0.f));
    wind.setTransform(openvdb::math::Transform::createLinearTransform(1.0f));
    wind.setName("wind");
    auto wacc = wind.getAccessor();
    for (int z = 0; z <= 3; ++z)
        for (int y = 0; y <= 3; ++y)
            for (int x = 0; x <= 3; ++x) {
                wacc.setValue(openvdb::Coord(x, y, z), openvdb::Vec3f(0.f, 1.f, 0.f));
            }

    std::vector<openvdb::GridBase::Ptr> grids;
    grids.push_back(grid.copy());
    grids.push_back(wind.copy());
    openvdb::io::File file(path);
    file.write(grids);
    file.close();
    return true;
}

bool vdb_to_pgrid(const char* vdb_path, const char* grid_name, const char* out_pgrid,
                  std::string& err) {
    openvdb::initialize();
    openvdb::io::File file(vdb_path);
    file.open();
    openvdb::GridPtrVecPtr grids = file.getGrids();
    file.close();
    if (!grids || grids->empty()) {
        err = "no grids in vdb";
        return false;
    }

    openvdb::GridBase::Ptr base;
    if (grid_name && grid_name[0]) {
        for (auto& g : *grids) {
            if (g->getName() == grid_name) { base = g; break; }
        }
        if (!base) {
            err = std::string("grid '") + grid_name + "' not found";
            return false;
        }
    } else {
        base = grids->front();
    }

    // 向量场（Vec3S）
    if (base->isType<openvdb::Vec3SGrid>()) {
        auto grid = openvdb::gridPtrCast<openvdb::Vec3SGrid>(base);
        const auto bbox = grid->evalActiveVoxelBoundingBox();
        if (bbox.empty()) { err = "grid has no active voxels"; return false; }
        const openvdb::Coord dims = bbox.dim();
        openvdb::Vec3d origin;
        double cell = 0.0;
        if (!uniform_axis_aligned_transform(*grid, origin, cell)) {
            err = "pgrid requires a positive uniform axis-aligned VDB transform";
            return false;
        }
        const openvdb::Coord start = bbox.getStart();
        if (dims.x() <= 0 || dims.y() <= 0 || dims.z() <= 0 ||
            (uint64_t)dims.x() > std::numeric_limits<u32>::max() ||
            (uint64_t)dims.y() > std::numeric_limits<u32>::max() ||
            (uint64_t)dims.z() > std::numeric_limits<u32>::max()) {
            err = "VDB active bounds exceed pgrid dimensions";
            return false;
        }
        const size_t nx = (size_t)dims.x(), ny = (size_t)dims.y(), nz = (size_t)dims.z();
        if (nx > std::numeric_limits<size_t>::max() / ny || nx * ny > std::numeric_limits<size_t>::max() / nz ||
            nx * ny * nz > std::vector<float>().max_size() / 3) {
            err = "VDB active bounds overflow pgrid storage";
            return false;
        }
        std::vector<float> data(nx * ny * nz * 3, 0.f);
        for (u32 z = 0; z < (u32)dims.z(); ++z)
            for (u32 y = 0; y < (u32)dims.y(); ++y)
                for (u32 x = 0; x < (u32)dims.x(); ++x) {
                    const openvdb::Vec3f v = grid->tree().getValue(
                        openvdb::Coord(start.x() + (int)x, start.y() + (int)y, start.z() + (int)z));
                    if (!std::isfinite(v.x()) || !std::isfinite(v.y()) || !std::isfinite(v.z())) {
                        err = "VDB vector field contains non-finite value";
                        return false;
                    }
                    const size_t idx = ((size_t)z * ny + y) * nx + x;
                    data[idx * 3] = v.x();
                    data[idx * 3 + 1] = v.y();
                    data[idx * 3 + 2] = v.z();
            }
        return write_pgrid_file(out_pgrid, 1u, (u32)dims.x(), (u32)dims.y(), (u32)dims.z(),
                                (float)(origin.x() + start.x() * cell),
                                (float)(origin.y() + start.y() * cell),
                                (float)(origin.z() + start.z() * cell),
                                (float)cell, 0.f, data, err);
    }

    // 标量场（Float，SDF/密度）
    if (base->isType<openvdb::FloatGrid>()) {
        auto grid = openvdb::gridPtrCast<openvdb::FloatGrid>(base);
        const auto bbox = grid->evalActiveVoxelBoundingBox();
        if (bbox.empty()) { err = "grid has no active voxels"; return false; }
        const openvdb::Coord dims = bbox.dim();
        openvdb::Vec3d origin;
        double cell = 0.0;
        if (!uniform_axis_aligned_transform(*grid, origin, cell)) {
            err = "pgrid requires a positive uniform axis-aligned VDB transform";
            return false;
        }
        const openvdb::Coord start = bbox.getStart();
        if (dims.x() <= 0 || dims.y() <= 0 || dims.z() <= 0 ||
            (uint64_t)dims.x() > std::numeric_limits<u32>::max() ||
            (uint64_t)dims.y() > std::numeric_limits<u32>::max() ||
            (uint64_t)dims.z() > std::numeric_limits<u32>::max()) {
            err = "VDB active bounds exceed pgrid dimensions";
            return false;
        }
        const size_t nx = (size_t)dims.x(), ny = (size_t)dims.y(), nz = (size_t)dims.z();
        if (nx > std::numeric_limits<size_t>::max() / ny || nx * ny > std::numeric_limits<size_t>::max() / nz ||
            nx * ny * nz > std::vector<float>().max_size()) {
            err = "VDB active bounds overflow pgrid storage";
            return false;
        }
        std::vector<float> data(nx * ny * nz, 0.f);
        for (u32 z = 0; z < (u32)dims.z(); ++z)
            for (u32 y = 0; y < (u32)dims.y(); ++y)
                for (u32 x = 0; x < (u32)dims.x(); ++x) {
                    const float value = grid->tree().getValue(
                        openvdb::Coord(start.x() + (int)x, start.y() + (int)y, start.z() + (int)z));
                    if (!std::isfinite(value)) { err = "VDB scalar field contains non-finite value"; return false; }
                    data[((size_t)z * ny + y) * nx + x] = value;
                }
        return write_pgrid_file(out_pgrid, 0u, (u32)dims.x(), (u32)dims.y(), (u32)dims.z(),
                                (float)(origin.x() + start.x() * cell),
                                (float)(origin.y() + start.y() * cell),
                                (float)(origin.z() + start.z() * cell),
                                (float)cell, 0.f, data, err);
    }

    err = "unsupported grid type (only Float/Vec3 float grids)";
    return false;
}

} // namespace pfx_convert
