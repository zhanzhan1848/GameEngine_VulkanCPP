#include "Engine/Fluid/LiquidSurfaceMesh.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <unordered_map>
#include <utility>

namespace primal::fluid {
namespace {

struct GridShape {
    Vec3 minimum{};
    Vec3 maximum{};
    std::array<std::uint32_t, 3> dimensions{};
    std::size_t sampleCount{0};
};

struct EdgeKey {
    std::uint32_t a{0};
    std::uint32_t b{0};
    bool operator==(const EdgeKey&) const = default;
};

struct EdgeKeyHash {
    std::size_t operator()(const EdgeKey& key) const noexcept {
        const std::uint64_t value = (std::uint64_t(key.a) << 32) | key.b;
        return std::hash<std::uint64_t>{}(value);
    }
};

bool finite_vec(const Vec3& value) {
    return std::isfinite(value[0]) && std::isfinite(value[1]) &&
           std::isfinite(value[2]);
}

bool fail(std::string* error, const char* reason) {
    if (error) *error = reason;
    return false;
}

std::size_t index_of(const GridShape& grid, std::uint32_t x,
                     std::uint32_t y, std::uint32_t z) {
    return (std::size_t(z) * grid.dimensions[1] + y) * grid.dimensions[0] + x;
}

bool make_grid(const std::vector<Particle>& particles,
               const LiquidSurfaceMeshConfig& config,
               GridShape& grid) {
    const float margin = config.supportRadiusMeters + config.cellSizeMeters * 2.0f;
    for (std::size_t axis = 0; axis < 3; ++axis) {
        float minimum = std::numeric_limits<float>::max();
        float maximum = std::numeric_limits<float>::lowest();
        for (const Particle& particle : particles) {
            minimum = std::min(minimum, particle.position[axis]);
            maximum = std::max(maximum, particle.position[axis]);
        }
        grid.minimum[axis] = minimum - margin;
        grid.maximum[axis] = maximum + margin;
        const double intervals = std::ceil(
            (double(grid.maximum[axis]) - grid.minimum[axis]) /
            config.cellSizeMeters);
        if (!std::isfinite(intervals) || intervals < 1.0 ||
            intervals >= std::numeric_limits<std::uint32_t>::max()) return false;
        grid.dimensions[axis] = static_cast<std::uint32_t>(intervals) + 1;
    }

    const std::uint64_t maximumSamples = config.maximumGridSamples;
    std::uint64_t count = grid.dimensions[0];
    if (count > maximumSamples / grid.dimensions[1]) return false;
    count *= grid.dimensions[1];
    if (count > maximumSamples / grid.dimensions[2]) return false;
    count *= grid.dimensions[2];
    if (count > std::numeric_limits<std::uint32_t>::max()) return false;
    grid.sampleCount = static_cast<std::size_t>(count);
    return true;
}

void accumulate_field(const std::vector<Particle>& particles,
                      const LiquidSurfaceMeshConfig& config,
                      const GridShape& grid,
                      std::vector<float>& field) {
    const float inverseCell = 1.0f / config.cellSizeMeters;
    const float radiusSquared = config.supportRadiusMeters *
                                config.supportRadiusMeters;
    const std::int32_t reach = static_cast<std::int32_t>(
        std::ceil(config.supportRadiusMeters * inverseCell));

    for (const Particle& particle : particles) {
        std::array<std::int32_t, 3> center{};
        for (std::size_t axis = 0; axis < 3; ++axis) {
            center[axis] = static_cast<std::int32_t>(std::lround(
                (particle.position[axis] - grid.minimum[axis]) * inverseCell));
        }
        const std::int32_t lowX = std::max(0, center[0] - reach);
        const std::int32_t lowY = std::max(0, center[1] - reach);
        const std::int32_t lowZ = std::max(0, center[2] - reach);
        const std::int32_t highX = std::min(
            std::int32_t(grid.dimensions[0]) - 1, center[0] + reach);
        const std::int32_t highY = std::min(
            std::int32_t(grid.dimensions[1]) - 1, center[1] + reach);
        const std::int32_t highZ = std::min(
            std::int32_t(grid.dimensions[2]) - 1, center[2] + reach);

        for (std::int32_t z = lowZ; z <= highZ; ++z) {
            for (std::int32_t y = lowY; y <= highY; ++y) {
                for (std::int32_t x = lowX; x <= highX; ++x) {
                    const float dx = grid.minimum[0] + float(x) *
                        config.cellSizeMeters - particle.position[0];
                    const float dy = grid.minimum[1] + float(y) *
                        config.cellSizeMeters - particle.position[1];
                    const float dz = grid.minimum[2] + float(z) *
                        config.cellSizeMeters - particle.position[2];
                    const float distanceSquared = dx * dx + dy * dy + dz * dz;
                    if (distanceSquared >= radiusSquared) continue;
                    const float remaining = 1.0f - distanceSquared / radiusSquared;
                    const float kernel = remaining * remaining * remaining;
                    field[index_of(grid, std::uint32_t(x), std::uint32_t(y),
                                   std::uint32_t(z))] += kernel;
                }
            }
        }
    }
}

void perturb_iso_ties(std::vector<float>& field, float isoValue) {
    const float epsilon = std::max(1.0e-6f, std::abs(isoValue) * 1.0e-5f);
    for (std::size_t node = 0; node < field.size(); ++node) {
        if (std::abs(field[node] - isoValue) > epsilon) continue;
        std::uint32_t hash = static_cast<std::uint32_t>(node) * 0x9e3779b9u;
        hash ^= hash >> 16u;
        hash *= 0x7feb352du;
        hash ^= hash >> 15u;
        field[node] = isoValue + ((hash & 1u) ? epsilon : -epsilon);
    }
}

std::vector<Vec3> compute_gradients(const GridShape& grid,
                                    const std::vector<float>& field,
                                    float cellSize) {
    std::vector<Vec3> gradients(grid.sampleCount);
    const std::uint32_t xSize = grid.dimensions[0];
    const std::uint32_t ySize = grid.dimensions[1];
    const std::uint32_t zSize = grid.dimensions[2];

    for (std::uint32_t z = 0; z < zSize; ++z) {
        for (std::uint32_t y = 0; y < ySize; ++y) {
            for (std::uint32_t x = 0; x < xSize; ++x) {
                const std::uint32_t xLow = x == 0 ? x : x - 1;
                const std::uint32_t xHigh = std::min(x + 1, xSize - 1);
                const std::uint32_t yLow = y == 0 ? y : y - 1;
                const std::uint32_t yHigh = std::min(y + 1, ySize - 1);
                const std::uint32_t zLow = z == 0 ? z : z - 1;
                const std::uint32_t zHigh = std::min(z + 1, zSize - 1);
                const float xSpan = float(xHigh - xLow) * cellSize;
                const float ySpan = float(yHigh - yLow) * cellSize;
                const float zSpan = float(zHigh - zLow) * cellSize;
                const std::size_t index = index_of(grid, x, y, z);
                gradients[index] = {
                    xSpan > 0.0f ? (field[index_of(grid, xHigh, y, z)] -
                                    field[index_of(grid, xLow, y, z)]) / xSpan : 0.0f,
                    ySpan > 0.0f ? (field[index_of(grid, x, yHigh, z)] -
                                    field[index_of(grid, x, yLow, z)]) / ySpan : 0.0f,
                    zSpan > 0.0f ? (field[index_of(grid, x, y, zHigh)] -
                                    field[index_of(grid, x, y, zLow)]) / zSpan : 0.0f
                };
            }
        }
    }
    return gradients;
}

bool normalize(Vec3& value) {
    const float magnitudeSquared = value[0] * value[0] +
                                   value[1] * value[1] +
                                   value[2] * value[2];
    if (!std::isfinite(magnitudeSquared) || magnitudeSquared < 1.0e-16f)
        return false;
    const float inverseLength = 1.0f / std::sqrt(magnitudeSquared);
    for (float& component : value) component *= inverseLength;
    return true;
}

struct SurfaceBuilder {
    const GridShape& grid;
    const std::vector<float>& field;
    const std::vector<Vec3>& gradients;
    const LiquidSurfaceMeshConfig& config;
    LiquidSurfaceMeshData& mesh;
    std::unordered_map<EdgeKey, std::uint32_t, EdgeKeyHash> edgeVertices;

    // Intersect the opposite isosurface in the nearest grid-axis direction.
    // Project that chord onto the normal so a sloping sheet remains optically thin.
    float normal_thickness(std::uint32_t inner, const std::array<std::uint32_t, 3>& cell,
                           const LiquidSurfaceVertex& vertex) const {
        const Vec3& n = vertex.normal;
        std::size_t axis = std::abs(n[1]) > std::abs(n[0]) ? 1 : 0;
        if (std::abs(n[2]) > std::abs(n[axis])) axis = 2;
        const int direction = n[axis] > 0.0f ? -1 : 1;
        const std::ptrdiff_t strides[] = {1, std::ptrdiff_t(grid.dimensions[0]),
            std::ptrdiff_t(grid.dimensions[0]) * std::ptrdiff_t(grid.dimensions[1])};
        const auto stride = strides[axis] * direction;
        auto index = std::ptrdiff_t(inner);
        int coordinate = static_cast<int>(cell[axis]);
        const int end = direction < 0 ? 0 : static_cast<int>(grid.dimensions[axis]) - 1;
        while (coordinate != end && field[index + stride] >= config.isoValue) {
            coordinate += direction;
            index += stride;
        }
        float crossing = float(coordinate);
        if (coordinate != end) {
            const float inside = field[index];
            crossing += direction * (inside - config.isoValue) / (inside - field[index + stride]);
        }
        const float exit = grid.minimum[axis] + crossing * config.cellSizeMeters;
        return std::max(0.25f * config.cellSizeMeters,
                        (vertex.positionMeters[axis] - exit) * n[axis]);
    }

    std::uint32_t edge_vertex(std::uint32_t first, std::uint32_t second) {
        const float firstValue = field[first];
        const float secondValue = field[second];
        const float denominator = secondValue - firstValue;
        float amount = std::clamp(
            (config.isoValue - firstValue) /
                (std::abs(denominator) < 1.0e-12f ? 0.5f : denominator),
            0.0f, 1.0f);
        EdgeKey key{std::min(first, second), std::max(first, second)};
        if (const auto found = edgeVertices.find(key); found != edgeVertices.end())
            return found->second;

        const std::uint32_t xSize = grid.dimensions[0];
        const std::uint32_t ySize = grid.dimensions[1];
        auto coordinates = [&](std::uint32_t index) {
            const std::uint32_t x = index % xSize;
            const std::uint32_t yz = index / xSize;
            const std::uint32_t y = yz % ySize;
            const std::uint32_t z = yz / ySize;
            return std::array<std::uint32_t, 3>{x, y, z};
        };
        const auto a = coordinates(first);
        const auto b = coordinates(second);
        LiquidSurfaceVertex vertex{};
        for (std::size_t axis = 0; axis < 3; ++axis) {
            const float gridCoordinate = float(a[axis]) +
                (float(b[axis]) - float(a[axis])) * amount;
            vertex.positionMeters[axis] =
                grid.minimum[axis] + gridCoordinate * config.cellSizeMeters;
            vertex.normal[axis] = gradients[first][axis] +
                (gradients[second][axis] - gradients[first][axis]) * amount;
        }
        vertex.normal[0] = -vertex.normal[0];
        vertex.normal[1] = -vertex.normal[1];
        vertex.normal[2] = -vertex.normal[2];
        if (!normalize(vertex.normal)) vertex.normal = {0.0f, 1.0f, 0.0f};
        vertex.normalThicknessMeters = firstValue >= config.isoValue
            ? normal_thickness(first, a, vertex) : normal_thickness(second, b, vertex);
        vertex.uv = {vertex.positionMeters[0], vertex.positionMeters[2]};

        const std::uint32_t result = static_cast<std::uint32_t>(mesh.vertices.size());
        mesh.vertices.push_back(vertex);
        edgeVertices.emplace(key, result);
        return result;
    }

    void triangle(std::uint32_t a, std::uint32_t b, std::uint32_t c, bool flipWinding) {
        if (a == b || b == c || c == a) return;
        const Vec3& pa = mesh.vertices[a].positionMeters;
        const Vec3& pb = mesh.vertices[b].positionMeters;
        const Vec3& pc = mesh.vertices[c].positionMeters;
        const Vec3 ab{pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]};
        const Vec3 ac{pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]};
        Vec3 face{
            ab[1] * ac[2] - ab[2] * ac[1],
            ab[2] * ac[0] - ab[0] * ac[2],
            ab[0] * ac[1] - ab[1] * ac[0]
        };
        const float areaSquared = face[0] * face[0] + face[1] * face[1] +
                                  face[2] * face[2];
        if (!std::isfinite(areaSquared) || areaSquared == 0.0f) return;
        if (flipWinding) std::swap(b, c);
        mesh.indices.push_back(a);
        mesh.indices.push_back(b);
        mesh.indices.push_back(c);
    }

    void tetrahedron(const std::array<std::uint32_t, 4>& nodes) {
        std::array<std::uint32_t, 4> inside{};
        std::array<std::uint32_t, 4> outside{};
        std::uint32_t insideCount = 0;
        std::uint32_t outsideCount = 0;
        // The six reference tetrahedra have positive orientation. Moving each
        // inside corner ahead of the preceding outside corners changes winding
        // once per swap. This keeps neighbouring faces consistently oriented
        // even where the smoothed shading normal differs from the local plane.
        bool flipWinding = false;
        for (std::uint32_t node : nodes) {
            if (field[node] >= config.isoValue) {
                if (outsideCount % 2) flipWinding = !flipWinding;
                inside[insideCount++] = node;
            } else {
                outside[outsideCount++] = node;
            }
        }
        if (insideCount == 0 || insideCount == 4) return;

        if (insideCount == 1 || insideCount == 3) {
            const bool reverse = insideCount == 3;
            const std::uint32_t pivot = reverse ? outside[0] : inside[0];
            const auto& targets = reverse ? inside : outside;
            const std::uint32_t a = edge_vertex(pivot, targets[0]);
            const std::uint32_t b = edge_vertex(pivot, targets[1]);
            const std::uint32_t c = edge_vertex(pivot, targets[2]);
            triangle(a, b, c, flipWinding);
            return;
        }

        const std::uint32_t ac = edge_vertex(inside[0], outside[0]);
        const std::uint32_t ad = edge_vertex(inside[0], outside[1]);
        const std::uint32_t bc = edge_vertex(inside[1], outside[0]);
        const std::uint32_t bd = edge_vertex(inside[1], outside[1]);
        triangle(ac, ad, bd, flipWinding);
        triangle(ac, bd, bc, flipWinding);
    }

    bool build() {
        constexpr std::array<std::array<std::uint8_t, 4>, 6> tetrahedra{{
            {{0, 1, 3, 7}}, {{0, 3, 2, 7}}, {{0, 2, 6, 7}},
            {{0, 6, 4, 7}}, {{0, 4, 5, 7}}, {{0, 5, 1, 7}}
        }};
        constexpr std::array<std::array<std::uint8_t, 3>, 8> cornerOffsets{{
            {{0, 0, 0}}, {{1, 0, 0}}, {{0, 1, 0}}, {{1, 1, 0}},
            {{0, 0, 1}}, {{1, 0, 1}}, {{0, 1, 1}}, {{1, 1, 1}}
        }};

        const std::uint32_t xSize = grid.dimensions[0];
        const std::uint32_t ySize = grid.dimensions[1];
        const std::uint32_t zSize = grid.dimensions[2];
        for (std::uint32_t z = 0; z + 1 < zSize; ++z) {
            for (std::uint32_t y = 0; y + 1 < ySize; ++y) {
                for (std::uint32_t x = 0; x + 1 < xSize; ++x) {
                    std::array<std::uint32_t, 8> corners{};
                    for (std::size_t corner = 0; corner < corners.size(); ++corner) {
                        const auto& offset = cornerOffsets[corner];
                        corners[corner] = static_cast<std::uint32_t>(index_of(
                            grid, x + offset[0], y + offset[1], z + offset[2]));
                    }
                    for (const auto& tetrahedronCorners : tetrahedra) {
                        std::array<std::uint32_t, 4> nodes{};
                        for (std::size_t i = 0; i < nodes.size(); ++i)
                            nodes[i] = corners[tetrahedronCorners[i]];
                        tetrahedron(nodes);
                        if (mesh.vertices.size() > config.maximumVertices)
                            return false;
                    }
                }
            }
        }
        return true;
    }
};

} // namespace

bool BuildLiquidSurfaceMesh(const std::vector<Particle>& particles,
                            const LiquidSurfaceMeshConfig& config,
                            LiquidSurfaceMeshData& output,
                            std::string* error) {
    if (particles.empty() || particles.size() > 65536)
        return fail(error, "particle count must be between 1 and 65536");
    if (!std::isfinite(config.cellSizeMeters) ||
        !std::isfinite(config.supportRadiusMeters) ||
        !std::isfinite(config.isoValue) || config.cellSizeMeters <= 0.0f ||
        config.supportRadiusMeters <= config.cellSizeMeters ||
        config.isoValue <= 0.0f || config.maximumGridSamples < 8 ||
        config.maximumVertices < 3)
        return fail(error, "invalid liquid surface reconstruction settings");
    for (const Particle& particle : particles) {
        if (!finite_vec(particle.position))
            return fail(error, "particle position must be finite");
    }

    GridShape grid{};
    if (!make_grid(particles, config, grid))
        return fail(error, "liquid surface sample grid exceeds its configured limit");

    LiquidSurfaceMeshData next{};
    next.sampleBounds = {grid.minimum, grid.maximum};
    next.cellSizeMeters = config.cellSizeMeters;
    next.isoValue = config.isoValue;
    std::vector<float> field(grid.sampleCount, 0.0f);
    accumulate_field(particles, config, grid, field);
    perturb_iso_ties(field, config.isoValue);
    const auto gradients = compute_gradients(grid, field, config.cellSizeMeters);
    SurfaceBuilder builder{grid, field, gradients, config, next, {}};
    if (!builder.build())
        return fail(error, "liquid surface exceeds its configured vertex limit");
    if (next.indices.empty())
        return fail(error, "particles did not produce a closed liquid surface");
    output = std::move(next);
    if (error) error->clear();
    return true;
}

bool ValidateClosedLiquidSurface(const LiquidSurfaceMeshData& mesh,
                                 std::string* error) {
    if (mesh.vertices.empty() || mesh.indices.empty() ||
        mesh.indices.size() % 3 != 0)
        return fail(error, "surface has no complete triangles");

    struct UndirectedEdge {
        std::uint32_t low;
        std::uint32_t high;
        bool operator==(const UndirectedEdge&) const = default;
    };
    struct UndirectedEdgeHash {
        std::size_t operator()(const UndirectedEdge& edge) const noexcept {
            return EdgeKeyHash{}({edge.low, edge.high});
        }
    };
    struct EdgeUsage { unsigned count = 0; int orientation = 0; };
    std::unordered_map<UndirectedEdge, EdgeUsage, UndirectedEdgeHash> edgeUse;
    edgeUse.reserve(mesh.indices.size());
    for (const LiquidSurfaceVertex& vertex : mesh.vertices) {
        Vec3 normal = vertex.normal;
        if (!finite_vec(vertex.positionMeters) || !finite_vec(vertex.normal) ||
            !normalize(normal))
            return fail(error, "surface contains a non-finite or zero normal");
    }

    for (std::size_t i = 0; i < mesh.indices.size(); i += 3) {
        const std::uint32_t a = mesh.indices[i];
        const std::uint32_t b = mesh.indices[i + 1];
        const std::uint32_t c = mesh.indices[i + 2];
        if (a >= mesh.vertices.size() || b >= mesh.vertices.size() ||
            c >= mesh.vertices.size() || a == b || b == c || c == a)
            return fail(error, "surface contains an invalid triangle index");
        const Vec3& pa = mesh.vertices[a].positionMeters;
        const Vec3& pb = mesh.vertices[b].positionMeters;
        const Vec3& pc = mesh.vertices[c].positionMeters;
        const Vec3 ab{pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]};
        const Vec3 ac{pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]};
        const float areaSquared =
            std::pow(ab[1] * ac[2] - ab[2] * ac[1], 2.0f) +
            std::pow(ab[2] * ac[0] - ab[0] * ac[2], 2.0f) +
            std::pow(ab[0] * ac[1] - ab[1] * ac[0], 2.0f);
        if (!std::isfinite(areaSquared) || areaSquared == 0.0f)
            return fail(error, "surface contains a degenerate triangle");
        for (const auto [x, y] : {std::pair{a, b}, std::pair{b, c}, std::pair{c, a}}) {
            const UndirectedEdge edge{std::min(x, y), std::max(x, y)};
            auto& usage = edgeUse[edge];
            ++usage.count;
            usage.orientation += x < y ? 1 : -1;
        }
    }
    for (const auto& [edge, uses] : edgeUse) {
        if (uses.count != 2 || uses.orientation != 0) {
            if (error) {
                *error = "surface edge " + std::to_string(edge.low) + "-" +
                    std::to_string(edge.high) + " has " + std::to_string(uses.count) +
                    " incident triangles (signed sum " + std::to_string(uses.orientation) + ") at (" +
                    std::to_string(mesh.vertices[edge.low].positionMeters[0]) + "," +
                    std::to_string(mesh.vertices[edge.low].positionMeters[1]) + "," +
                    std::to_string(mesh.vertices[edge.low].positionMeters[2]) + ") -> (" +
                    std::to_string(mesh.vertices[edge.high].positionMeters[0]) + "," +
                    std::to_string(mesh.vertices[edge.high].positionMeters[1]) + "," +
                    std::to_string(mesh.vertices[edge.high].positionMeters[2]) + ")";
            }
            return false;
        }
    }
    if (error) error->clear();
    return true;
}

} // namespace primal::fluid
