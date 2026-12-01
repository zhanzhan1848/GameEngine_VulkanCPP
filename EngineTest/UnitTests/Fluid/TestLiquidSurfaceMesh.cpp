#include "Engine/Fluid/LiquidSurfaceMesh.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <limits>
#include <string>
#include <vector>

namespace {
using primal::fluid::BuildLiquidSurfaceMesh;
using primal::fluid::LiquidSurfaceMeshConfig;
using primal::fluid::LiquidSurfaceMeshData;
using primal::fluid::LiquidConfig;
using primal::fluid::LiquidSolver;
using primal::fluid::Particle;
using primal::fluid::ValidateClosedLiquidSurface;

bool build_block(std::uint32_t side, LiquidSurfaceMeshData& mesh,
                 std::string& error) {
    std::vector<Particle> particles;
    particles.reserve(std::size_t(side) * side * side);
    for (std::uint32_t z = 0; z < side; ++z) {
        for (std::uint32_t y = 0; y < side; ++y) {
            for (std::uint32_t x = 0; x < side; ++x) {
                particles.push_back({
                    {-0.5f * float(side - 1) * 0.08f + float(x) * 0.08f,
                     0.5f + float(y) * 0.08f,
                     -0.5f * float(side - 1) * 0.08f + float(z) * 0.08f},
                    {0.0f, 0.0f, 0.0f},
                    0.512f});
            }
        }
    }
    LiquidSurfaceMeshConfig config;
    return BuildLiquidSurfaceMesh(particles, config, mesh, &error);
}

bool validate_moving_dense_release(std::string& error) {
    LiquidSolver solver;
    LiquidConfig solverConfig;
    solverConfig.bounds = {{-0.60f,0.0f,-0.60f},{0.60f,2.0f,0.60f}};
    solverConfig.smoothingRadiusMeters = 0.16f;
    solverConfig.particleRadiusMeters = 0.025f;
    solverConfig.maximumStepSeconds = 1.0f / 120.0f;
    if (!solver.Configure(solverConfig)) {
        error = "dense release solver configuration failed";
        return false;
    }

    std::vector<Particle> particles;
    particles.reserve(7u * 7u * 7u);
    for (std::uint32_t y = 0; y < 7; ++y) {
        for (std::uint32_t x = 0; x < 7; ++x) {
            for (std::uint32_t z = 0; z < 7; ++z) {
                particles.push_back({
                    {-0.51f + float(x) * 0.08f,
                     0.65f + float(y) * 0.08f,
                     -0.24f + float(z) * 0.08f},
                    {0.7f, 0.0f, 0.0f}, 0.512f});
            }
        }
    }
    if (!solver.AddParticles(particles)) {
        error = "dense release particles could not be seeded";
        return false;
    }

    LiquidSurfaceMeshConfig meshConfig;
    std::size_t minimumTriangles = std::numeric_limits<std::size_t>::max();
    std::size_t maximumTriangles = 0;
    for (std::uint32_t step = 0; step <= 192; ++step) {
        const float seconds = float(step) / 120.0f;
        if (step > 0 &&
            (!solver.SetObstacles({{{0.12f * std::sin(seconds), 0.22f, 0.0f}, 0.15f}}) ||
             !solver.Step(1.0f / 120.0f))) {
            error = "dense release solver step failed at frame " + std::to_string(step);
            return false;
        }

        LiquidSurfaceMeshData frameMesh;
        std::string frameError;
        if (!BuildLiquidSurfaceMesh(solver.particles(), meshConfig,
                                    frameMesh, &frameError) ||
            !ValidateClosedLiquidSurface(frameMesh, &frameError)) {
            error = "dense release surface failed at frame " +
                std::to_string(step) + ": " + frameError;
            return false;
        }
        minimumTriangles = std::min(minimumTriangles, frameMesh.indices.size() / 3);
        maximumTriangles = std::max(maximumTriangles, frameMesh.indices.size() / 3);
        for (const auto& vertex : frameMesh.vertices) {
            const float lengthSquared = vertex.normal[0] * vertex.normal[0] +
                                        vertex.normal[1] * vertex.normal[1] +
                                        vertex.normal[2] * vertex.normal[2];
            if (!std::isfinite(lengthSquared) ||
                std::abs(lengthSquared - 1.0f) > 1.0e-4f) {
                error = "dense release surface has a non-unit normal at frame " +
                    std::to_string(step);
                return false;
            }
        }
    }
    std::printf("moving release frames=193 triangles=[%zu,%zu] normals=unit closed=yes\n",
                minimumTriangles, maximumTriangles);
    return true;
}
} // namespace

int main() {
    LiquidSurfaceMeshData sparse{};
    std::string error;
    if (!build_block(3, sparse, error) ||
        !ValidateClosedLiquidSurface(sparse, &error)) {
        std::fprintf(stderr, "3x3x3 liquid surface: %s\n", error.c_str());
        return 1;
    }
    if (sparse.vertices.size() < 100 ||
        sparse.indices.size() / 3 < 100) {
        std::fprintf(stderr, "3x3x3 liquid surface is unexpectedly sparse\n");
        return 2;
    }

    LiquidSurfaceMeshData dense{};
    if (!build_block(7, dense, error) ||
        !ValidateClosedLiquidSurface(dense, &error)) {
        std::fprintf(stderr, "7x7x7 liquid surface: %s\n", error.c_str());
        return 3;
    }
    if (dense.vertices.size() <= sparse.vertices.size() ||
        dense.indices.size() <= sparse.indices.size()) {
        std::fprintf(stderr, "dense liquid surface did not add geometry\n");
        return 4;
    }
    std::size_t outwardTopNormals = 0;
    std::size_t outwardBottomNormals = 0;
    bool measuredBlockInterior = false;
    for (const auto& vertex : dense.vertices) {
        const float lengthSquared = vertex.normal[0] * vertex.normal[0] +
                                    vertex.normal[1] * vertex.normal[1] +
                                    vertex.normal[2] * vertex.normal[2];
        if (!std::isfinite(lengthSquared) || std::abs(lengthSquared - 1.0f) > 1.0e-4f) {
            std::fprintf(stderr, "liquid vertex has a non-unit normal\n");
            return 5;
        }
        if (vertex.positionMeters[1] > 0.96f && vertex.normal[1] > 0.0f)
            ++outwardTopNormals;
        if (vertex.positionMeters[1] < 0.52f && vertex.normal[1] < 0.0f)
            ++outwardBottomNormals;
        if (!std::isfinite(vertex.normalThicknessMeters) || vertex.normalThicknessMeters <= 0.0f)
            return 8;
        if (vertex.normal[1] > 0.98f && std::abs(vertex.positionMeters[0]) < 0.12f &&
            std::abs(vertex.positionMeters[2]) < 0.12f &&
            vertex.normalThicknessMeters > 0.44f && vertex.normalThicknessMeters < 0.68f)
            measuredBlockInterior = true;
    }
    if (!measuredBlockInterior) {
        std::fprintf(stderr, "liquid transmission did not span the measured block interior\n");
        return 8;
    }
    if (outwardTopNormals == 0 || outwardBottomNormals == 0) {
        std::fprintf(stderr, "liquid top/bottom normals do not point out of the surface\n");
        return 7;
    }
    if (!validate_moving_dense_release(error)) {
        std::fprintf(stderr, "%s\n", error.c_str());
        return 6;
    }

    std::printf("sparse particles=27 vertices=%zu triangles=%zu\n",
                sparse.vertices.size(), sparse.indices.size() / 3);
    std::printf("dense particles=343 vertices=%zu triangles=%zu outwardNormals(top/bottom)=%zu/%zu\n",
                dense.vertices.size(), dense.indices.size() / 3,
                outwardTopNormals, outwardBottomNormals);
    return 0;
}
