// Metal native port of Engine/Graphics/Vulkan/Shaders/Lumen/WorldBounceReconstruct.comp
// Frozen V5 fine-field temporal + curved-surface bilateral reconstruction.

#include <metal_stdlib>
using namespace metal;

#include "Lumen/SurfaceCacheData.metal"

struct BounceView {
    float4x4 inverseViewProjection;
    float4   jitter;
    uint4    counts;
    float4x4 forward[16];
    float4   poses[16];
};
static_assert(sizeof(BounceView) == 96 + 16 * 80, "BounceView ABI");

static inline float2 unpackHalf2(uint u) {
    return float2(as_type<half2>(u));
}

static inline float3 worldAt(constant BounceView& frame, float2 pixel, float depth, float2 dimensions) {
    float2 ndc = (pixel + 0.5f) / dimensions * float2(2.0f, -2.0f) + float2(-1.0f, 1.0f) - frame.jitter.xy;
    float4 h = frame.inverseViewProjection * float4(ndc, depth, 1.0f);
    return h.xyz / h.w;
}

static inline bool receiverPlane(
    constant BounceView& frame,
    depth2d<float> receiverDepth,
    int2 p, float z, int2 full, float3 world,
    thread float3& plane,
    thread float& surfaceStep)
{
    float3 axis[2];
    for (int i = 0; i < 2; ++i) {
        int2 d = (i == 0) ? int2(1, 0) : int2(0, 1);
        int2 lo = p - 2 * d, hi = p + 2 * d;
        bool left = (lo.x >= 0 && lo.y >= 0);
        bool right = (hi.x < full.x && hi.y < full.y);
        if (!left && !right) {
            surfaceStep = 0.0f;
            return false;
        }
        float zl1 = receiverDepth.read(uint2(clamp(p - d, int2(0), full - 1)), 0);
        float zl2 = receiverDepth.read(uint2(clamp(lo, int2(0), full - 1)), 0);
        float zr1 = receiverDepth.read(uint2(clamp(p + d, int2(0), full - 1)), 0);
        float zr2 = receiverDepth.read(uint2(clamp(hi, int2(0), full - 1)), 0);
        left = left && zl1 < 1.0f && zl2 < 1.0f;
        right = right && zr1 < 1.0f && zr2 < 1.0f;
        if (!left && !right) {
            surfaceStep = 0.0f;
            return false;
        }
        float el = abs((z - zl1) - (zl1 - zl2));
        float er = abs((z - zr1) - (zr1 - zr2));
        bool useLeft = left && (!right || el < er);
        axis[i] = worldAt(frame, float2(useLeft ? lo : hi), useLeft ? zl2 : zr2, float2(full)) - world;
    }
    surfaceStep = 0.5f * max(length(axis[0]), length(axis[1]));
    plane = cross(axis[0], axis[1]);
    float len2 = dot(plane, plane);
    if (!(len2 > 1e-20f)) return false;
    plane *= rsqrt(len2);
    return true;
}

kernel void worldBounceReconstruct(
    uint2                          gid            [[thread_position_in_grid]],
    depth2d<float>                 receiverDepth  [[texture(0)]],
    texture2d<float>               receiverNormal [[texture(1)]],
    texture2d<float>               samples        [[texture(2)]],
    texture2d<float, access::write> reconstructed [[texture(3)]],
    constant BounceView&           frame          [[buffer(4)]],
    device const uint4*            field          [[buffer(5)]])
{
    int2 xy = int2(gid);
    int2 extent = int2(reconstructed.get_width(), reconstructed.get_height());
    if (xy.x >= extent.x || xy.y >= extent.y) return;

    int2 full = int2(receiverDepth.get_width(), receiverDepth.get_height());
    int2 grid = int2(samples.get_width(), samples.get_height());
    float2 uv = (float2(xy) + 0.5f) / float2(extent);
    int2 pixel = min(int2(uv * float2(full)), full - 1);
    float depth = receiverDepth.read(uint2(pixel), 0);
    float4 result = float4(0.0f);

    if (depth < 1.0f) {
        float3 world = worldAt(frame, float2(pixel), depth, float2(full));
        float3 n = normalize(2.0f * receiverNormal.read(uint2(pixel), 0).xyz - 1.0f);
        float dx = length(worldAt(frame, float2(pixel) + float2(1.0f, 0.0f), depth, float2(full)) - world);
        float dy = length(worldAt(frame, float2(pixel) + float2(0.0f, 1.0f), depth, float2(full)) - world);
        float footprint = max(0.0001f, max(dx, dy));
        float3 g;
        float surfaceStep = 0.0f;
        bool havePlane = receiverPlane(frame, receiverDepth, pixel, depth, full, world, g, surfaceStep);
        if (!havePlane) g = n;
        if (dot(g, n) < 0.0f) g = -g;
        float stepPx = max(surfaceStep, footprint);

        if ((frame.counts.w & 0x200u) != 0u) {
            int2 fine = grid * 8;
            uint validPhases = 0u;
            for (uint h = 0u; h < 16u; ++h) {
                if (frame.poses[h].z > 0.5f) ++validPhases;
            }
            float total = 0.0f;
            if (validPhases < 16u && validPhases > 0u) {
                float tileSpan2 = 10000.0f * stepPx * stepPx;
                for (uint h = 0u; h < 16u; ++h) {
                    float4 phase = frame.poses[h];
                    if (phase.z < 0.5f) continue;
                    float4 clip = frame.forward[h] * float4(world, 1.0f);
                    if (clip.w <= 0.0f) continue;
                    float2 puv = (clip.xy / clip.w + phase.xy) * float2(0.5f, -0.5f) + 0.5f;
                    float2 off = float2((float(h) + 0.5f) / 16.0f,
                                        fract(float(reverse_bits(h)) * 2.3283064365386963e-10f + 1.0f / 32.0f));
                    int2 tileBase = clamp(int2(floor(puv * float2(fine) - off)) - 3, int2(0), fine - 8);
                    for (int y = 0; y < 8; ++y) {
                        for (int x = 0; x < 8; ++x) {
                            int2 q = tileBase + int2(x, y);
                            uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                            uint4 key = field[idx];
                            if (key.w == 0u) continue;
                            float3 keyPos = float3(as_type<float>(key.x), as_type<float>(key.y), as_type<float>(key.z));
                            float3 delta = keyPos - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(unpack_unorm4x8_to_float(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.65f || len2 > tileSpan2) continue;
                            uint4 v = field[idx + 1u];
                            float3 sg = octDecode(unpack_unorm2x16_to_float(v.z));
                            float dist = max(abs(dot(g, delta)), abs(dot(sg, delta)));
                            float tol = max(0.001f, 2.0f * footprint + 0.006f * sqrt(len2));
                            if (dot(g, sg) < 0.90f || dist >= 2.0f * tol) continue;
                            float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(unpackHalf2(v.x), unpackHalf2(v.y));
                            total += w;
                        }
                    }
                }
            } else if (validPhases >= 16u) {
                float maxSpan2 = 256.0f * stepPx * stepPx;
                for (uint h = 0u; h < 16u; ++h) {
                    float4 phase = frame.poses[h];
                    if (phase.z < 0.5f) continue;
                    float4 clip = frame.forward[h] * float4(world, 1.0f);
                    if (clip.w <= 0.0f) continue;
                    float2 puv = (clip.xy / clip.w + phase.xy) * float2(0.5f, -0.5f) + 0.5f;
                    int2 base = int2(floor(puv * float2(fine) - 0.5f));
                    for (int y = 0; y <= 1; ++y) {
                        for (int x = 0; x <= 1; ++x) {
                            int2 q = base + int2(x, y);
                            if (q.x < 0 || q.y < 0 || q.x >= fine.x || q.y >= fine.y) continue;
                            uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                            uint4 key = field[idx];
                            if (key.w == 0u) continue;
                            float3 keyPos = float3(as_type<float>(key.x), as_type<float>(key.y), as_type<float>(key.z));
                            float3 delta = keyPos - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(unpack_unorm4x8_to_float(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.65f || len2 > maxSpan2) continue;
                            uint4 v = field[idx + 1u];
                            float3 sg = octDecode(unpack_unorm2x16_to_float(v.z));
                            float dist = max(abs(dot(g, delta)), abs(dot(sg, delta)));
                            float tol = max(0.001f, 2.0f * footprint + 0.006f * sqrt(len2));
                            if (dot(g, sg) < 0.90f || dist >= 2.0f * tol) continue;
                            float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(unpackHalf2(v.x), unpackHalf2(v.y));
                            total += w;
                        }
                    }
                }
                if (total < 24.0f) {
                    float4 curvedResult = float4(0.0f);
                    float curvedTotal = 0.0f;
                    float disoccSpan2 = 784.0f * stepPx * stepPx;
                    for (uint h = 0u; h < 16u; ++h) {
                        float4 phase = frame.poses[h];
                        if (phase.z < 0.5f) continue;
                        float4 clip = frame.forward[h] * float4(world, 1.0f);
                        if (clip.w <= 0.0f) continue;
                        float2 puv = (clip.xy / clip.w + phase.xy) * float2(0.5f, -0.5f) + 0.5f;
                        int2 base = int2(floor(puv * float2(fine) - 0.5f));
                        for (int y = -1; y <= 2; ++y) {
                            for (int x = -1; x <= 2; ++x) {
                                int2 q = base + int2(x, y);
                                if (q.x < 0 || q.y < 0 || q.x >= fine.x || q.y >= fine.y) continue;
                                uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                                uint4 key = field[idx];
                                if (key.w == 0u) continue;
                                float3 keyPos = float3(as_type<float>(key.x), as_type<float>(key.y), as_type<float>(key.z));
                                float3 delta = keyPos - world;
                                float len2 = dot(delta, delta);
                                float3 sn = normalize(unpack_unorm4x8_to_float(key.w).xyz * 2.0f - 1.0f);
                                float nd = dot(sn, n);
                                if (nd < 0.65f || len2 > disoccSpan2) continue;
                                uint4 v = field[idx + 1u];
                                float dist = 0.5f * abs(dot(n + sn, delta));
                                float tol = max(0.002f, 3.0f * footprint + 0.015f * sqrt(len2));
                                if (dist >= 2.0f * tol) continue;
                                float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                                curvedResult += w * float4(unpackHalf2(v.x), unpackHalf2(v.y));
                                curvedTotal += w;
                            }
                        }
                    }
                    if (curvedTotal > total) {
                        result = curvedResult;
                        total = curvedTotal;
                    }
                }
            }
            if (total <= 1e-5f && (frame.counts.w & 0xffu) > 0u) {
                uint curH = (frame.counts.w & 0xffu) - 1u;
                float4 phase = frame.poses[curH];
                if (phase.z > 0.5f) {
                    float2 off = float2((float(curH) + 0.5f) / 16.0f,
                                        fract(float(reverse_bits(curH)) * 2.3283064365386963e-10f + 1.0f / 32.0f));
                    int2 base = clamp(int2(floor(uv * float2(fine) - off)) - 3, int2(0), fine - 8);
                    float fallbackSpan2 = 2500.0f * stepPx * stepPx;
                    for (int y = 0; y < 8; ++y) {
                        for (int x = 0; x < 8; ++x) {
                            int2 q = base + int2(x, y);
                            uint idx = 2u * (uint(fine.x * fine.y) * curH + uint(q.y * fine.x + q.x));
                            uint4 key = field[idx];
                            if (key.w == 0u) continue;
                            float3 keyPos = float3(as_type<float>(key.x), as_type<float>(key.y), as_type<float>(key.z));
                            float3 delta = keyPos - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(unpack_unorm4x8_to_float(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.50f || len2 > fallbackSpan2) continue;
                            uint4 v = field[idx + 1u];
                            float dist = 0.5f * abs(dot(n + sn, delta));
                            float tol = max(0.003f, 4.0f * footprint + 0.02f * sqrt(len2));
                            if (dist >= 2.0f * tol) continue;
                            float w = max(nd, 0.1f) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(unpackHalf2(v.x), unpackHalf2(v.y));
                            total += w;
                        }
                    }
                }
            }
            if (total > 1e-5f) result /= total;
        } else {
            float tolerance = max(0.0002f, 2.0f * footprint);
            float2 cell = uv * float2(grid) - 0.5f;
            float2 f = fract(cell);
            float total = 0.0f;
            for (int y = 0; y <= 1; ++y) {
                for (int x = 0; x <= 1; ++x) {
                    int2 q = clamp(int2(floor(cell)) + int2(x, y), int2(0), grid - 1);
                    int2 source = min(int2((float2(q) + 0.5f) / float2(grid) * float2(full)), full - 1);
                    float sd = receiverDepth.read(uint2(source), 0);
                    if (sd >= 1.0f) continue;
                    float3 sn = normalize(2.0f * receiverNormal.read(uint2(source), 0).xyz - 1.0f);
                    float3 delta = worldAt(frame, float2(source), sd, float2(full)) - world;
                    float3 otherPlane;
                    float otherStep;
                    bool commonPlane = havePlane && receiverPlane(frame, receiverDepth, source, sd, full, world + delta, otherPlane, otherStep);
                    if (commonPlane && dot(otherPlane, sn) < 0.0f) otherPlane = -otherPlane;
                    commonPlane = commonPlane && dot(g, otherPlane) > 0.94f;
                    float planeDistance = commonPlane
                        ? max(abs(dot(g, delta)), abs(dot(otherPlane, delta)))
                        : max(abs(dot(n, delta)), abs(dot(sn, delta)));
                    float tol = tolerance + 0.006f * length(delta);
                    float w = (x == 0 ? 1.0f - f.x : f.x) * (y == 0 ? 1.0f - f.y : f.y);
                    w *= smoothstep(0.65f, 0.97f, dot(n, sn)) * (1.0f - smoothstep(tol, 2.0f * tol, planeDistance));
                    result += w * samples.read(uint2(q), 0);
                    total += w;
                }
            }
            if (total > 0.0001f) result /= total;
        }
    }
    reconstructed.write(result, uint2(xy));
}
