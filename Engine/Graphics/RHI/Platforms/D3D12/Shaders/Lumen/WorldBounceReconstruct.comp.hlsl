// Frozen V5 WorldBounceReconstruct compute shader for D3D12 (HLSL 2021).
// Exact line-for-line port of Engine/Graphics/Vulkan/shaders/Lumen/WorldBounceReconstruct.comp.

Texture2D<float4>   receiverDepth  : register(t0, space0);
Texture2D<float4>   receiverNormal : register(t1, space0);
Texture2D<float4>   samplesTex     : register(t2, space0);
RWTexture2D<float4> reconstructed  : register(u3, space0);

cbuffer View : register(b4, space0) {
    row_major float4x4 inverseViewProjection : packoffset(c0);
    float4             jitter                : packoffset(c4);
    uint4              counts                : packoffset(c5);
    row_major float4x4 forward[16]           : packoffset(c6);
    float4             poses[16]             : packoffset(c70);
};

ByteAddressBuffer fieldBuf : register(t5, space0);

float2 brUnpackHalf2x16(uint p) {
    return float2(f16tof32(p & 0xffffu), f16tof32((p >> 16u) & 0xffffu));
}

float4 brUnpackUnorm4x8(uint p) {
    return float4(float(p & 255u), float((p >> 8u) & 255u),
                  float((p >> 16u) & 255u), float((p >> 24u) & 255u)) * (1.0f / 255.0f);
}

float2 brUnpackUnorm2x16(uint p) {
    return float2(float(p & 65535u), float((p >> 16u) & 65535u)) * (1.0f / 65535.0f);
}

float3 brOctDecode(float2 f) {
    f = f * 2.0f - 1.0f;
    float3 n = float3(f.x, f.y, 1.0f - abs(f.x) - abs(f.y));
    float t = clamp(-n.z, 0.0f, 1.0f);
    n.xy += lerp(float2(t, t), float2(-t, -t), step(float2(0.0f, 0.0f), n.xy));
    return normalize(n);
}

float3 brWorldAt(float2 pixel, float depth, float2 dimensions) {
    float2 ndc = (pixel + 0.5f) / dimensions * float2(2.0f, -2.0f) + float2(-1.0f, 1.0f) - jitter.xy;
    float4 h = mul(float4(ndc, depth, 1.0f), inverseViewProjection);
    return h.xyz / h.w;
}

bool brReceiverPlane(int2 p, float z, int2 full, float3 world, out float3 plane, out float surfaceStep) {
    plane = float3(0.0f, 1.0f, 0.0f);
    surfaceStep = 0.0f;
    float3 axis[2];
    [unroll]
    for (int i = 0; i < 2; ++i) {
        int2 d = (i == 0) ? int2(1, 0) : int2(0, 1);
        int2 lo = p - 2 * d, hi = p + 2 * d;
        bool left  = all(lo >= int2(0, 0));
        bool right = all(hi < full);
        if (!left && !right) return false;
        float zl1 = receiverDepth.Load(int3(clamp(p - d, int2(0, 0), full - 1), 0)).r;
        float zl2 = receiverDepth.Load(int3(clamp(lo,    int2(0, 0), full - 1), 0)).r;
        float zr1 = receiverDepth.Load(int3(clamp(p + d, int2(0, 0), full - 1), 0)).r;
        float zr2 = receiverDepth.Load(int3(clamp(hi,    int2(0, 0), full - 1), 0)).r;
        left  = left  && zl1 < 1.0f && zl2 < 1.0f;
        right = right && zr1 < 1.0f && zr2 < 1.0f;
        if (!left && !right) return false;
        float el = abs((z - zl1) - (zl1 - zl2));
        float er = abs((z - zr1) - (zr1 - zr2));
        bool useLeft = left && (!right || el < er);
        axis[i] = brWorldAt(float2(useLeft ? lo : hi), useLeft ? zl2 : zr2, float2(full)) - world;
    }
    surfaceStep = 0.5f * max(length(axis[0]), length(axis[1]));
    plane = cross(axis[0], axis[1]);
    float len2 = dot(plane, plane);
    if (!(len2 > 1e-20f)) return false;
    plane *= rsqrt(len2);
    return true;
}

[numthreads(8, 8, 1)]
void main(uint3 dtid : SV_DispatchThreadID) {
    int2 xy = int2(dtid.xy);
    uint extW, extH, fullW, fullH, gridW, gridH;
    reconstructed.GetDimensions(extW, extH);
    if (xy.x >= int(extW) || xy.y >= int(extH)) return;
    receiverDepth.GetDimensions(fullW, fullH);
    samplesTex.GetDimensions(gridW, gridH);
    int2 extent = int2(int(extW), int(extH));
    int2 full = int2(int(fullW), int(fullH));
    int2 grid = int2(int(gridW), int(gridH));

    float2 uv = (float2(xy) + 0.5f) / float2(extent);
    int2 pixel = min(int2(uv * float2(full)), full - 1);
    float depth = receiverDepth.Load(int3(pixel, 0)).r;
    float4 result = float4(0.0f, 0.0f, 0.0f, 0.0f);

    if (depth < 1.0f) {
        float3 world = brWorldAt(float2(pixel), depth, float2(full));
        float3 n = normalize(2.0f * receiverNormal.Load(int3(pixel, 0)).xyz - 1.0f);
        float dx = length(brWorldAt(float2(pixel) + float2(1.0f, 0.0f), depth, float2(full)) - world);
        float dy = length(brWorldAt(float2(pixel) + float2(0.0f, 1.0f), depth, float2(full)) - world);
        float footprint = max(0.0001f, max(dx, dy));
        float3 g;
        float surfaceStep = 0.0f;
        bool havePlane = brReceiverPlane(pixel, depth, full, world, g, surfaceStep);
        if (!havePlane) g = n;
        if (dot(g, n) < 0.0f) g = -g;
        float stepPx = max(surfaceStep, footprint);

        if ((counts.w & 0x200u) != 0u) {
            int2 fine = grid * 8;
            uint validPhases = 0u;
            for (uint h = 0u; h < 16u; ++h) {
                if (poses[h].z > 0.5f) ++validPhases;
            }
            float total = 0.0f;
            if (validPhases < 16u && validPhases > 0u) {
                float tileSpan2 = 10000.0f * stepPx * stepPx;
                for (uint h = 0u; h < 16u; ++h) {
                    float4 ph = poses[h];
                    if (ph.z < 0.5f) continue;
                    float4 clip = mul(float4(world, 1.0f), forward[h]);
                    if (clip.w <= 0.0f) continue;
                    float2 puv = (clip.xy / clip.w + ph.xy) * float2(0.5f, -0.5f) + 0.5f;
                    float2 off = float2((float(h) + 0.5f) / 16.0f, frac(float(reversebits(h)) * 2.3283064365386963e-10f + 1.0f / 32.0f));
                    int2 tileBase = clamp(int2(floor(puv * float2(fine) - off)) - 3, int2(0, 0), fine - 8);
                    for (int y = 0; y < 8; ++y) {
                        for (int x = 0; x < 8; ++x) {
                            int2 q = tileBase + int2(x, y);
                            uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                            uint4 key = fieldBuf.Load4(idx * 16u);
                            if (key.w == 0u) continue;
                            float3 delta = asfloat(key.xyz) - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(brUnpackUnorm4x8(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.65f || len2 > tileSpan2) continue;
                            uint4 v = fieldBuf.Load4((idx + 1u) * 16u);
                            float3 sg = brOctDecode(brUnpackUnorm2x16(v.z));
                            float dist = max(abs(dot(g, delta)), abs(dot(sg, delta)));
                            float tol = max(0.001f, 2.0f * footprint + 0.006f * sqrt(len2));
                            if (dot(g, sg) < 0.90f || dist >= 2.0f * tol) continue;
                            float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(brUnpackHalf2x16(v.x), brUnpackHalf2x16(v.y));
                            total += w;
                        }
                    }
                }
            } else if (validPhases >= 16u) {
                float maxSpan2 = 256.0f * stepPx * stepPx;
                for (uint h = 0u; h < 16u; ++h) {
                    float4 ph = poses[h];
                    if (ph.z < 0.5f) continue;
                    float4 clip = mul(float4(world, 1.0f), forward[h]);
                    if (clip.w <= 0.0f) continue;
                    float2 puv = (clip.xy / clip.w + ph.xy) * float2(0.5f, -0.5f) + 0.5f;
                    int2 base = int2(floor(puv * float2(fine) - 0.5f));
                    for (int y = 0; y <= 1; ++y) {
                        for (int x = 0; x <= 1; ++x) {
                            int2 q = base + int2(x, y);
                            if (any(q < int2(0, 0)) || any(q >= fine)) continue;
                            uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                            uint4 key = fieldBuf.Load4(idx * 16u);
                            if (key.w == 0u) continue;
                            float3 delta = asfloat(key.xyz) - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(brUnpackUnorm4x8(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.65f || len2 > maxSpan2) continue;
                            uint4 v = fieldBuf.Load4((idx + 1u) * 16u);
                            float3 sg = brOctDecode(brUnpackUnorm2x16(v.z));
                            float dist = max(abs(dot(g, delta)), abs(dot(sg, delta)));
                            float tol = max(0.001f, 2.0f * footprint + 0.006f * sqrt(len2));
                            if (dot(g, sg) < 0.90f || dist >= 2.0f * tol) continue;
                            float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(brUnpackHalf2x16(v.x), brUnpackHalf2x16(v.y));
                            total += w;
                        }
                    }
                }
                if (total < 24.0f) {
                    float4 curvedResult = float4(0.0f, 0.0f, 0.0f, 0.0f);
                    float curvedTotal = 0.0f;
                    float disoccSpan2 = 784.0f * stepPx * stepPx;
                    for (uint h = 0u; h < 16u; ++h) {
                        float4 ph = poses[h];
                        if (ph.z < 0.5f) continue;
                        float4 clip = mul(float4(world, 1.0f), forward[h]);
                        if (clip.w <= 0.0f) continue;
                        float2 puv = (clip.xy / clip.w + ph.xy) * float2(0.5f, -0.5f) + 0.5f;
                        int2 base = int2(floor(puv * float2(fine) - 0.5f));
                        for (int y = -1; y <= 2; ++y) {
                            for (int x = -1; x <= 2; ++x) {
                                int2 q = base + int2(x, y);
                                if (any(q < int2(0, 0)) || any(q >= fine)) continue;
                                uint idx = 2u * (uint(fine.x * fine.y) * h + uint(q.y * fine.x + q.x));
                                uint4 key = fieldBuf.Load4(idx * 16u);
                                if (key.w == 0u) continue;
                                float3 delta = asfloat(key.xyz) - world;
                                float len2 = dot(delta, delta);
                                float3 sn = normalize(brUnpackUnorm4x8(key.w).xyz * 2.0f - 1.0f);
                                float nd = dot(sn, n);
                                if (nd < 0.65f || len2 > disoccSpan2) continue;
                                uint4 v = fieldBuf.Load4((idx + 1u) * 16u);
                                float dist = 0.5f * abs(dot(n + sn, delta));
                                float tol = max(0.002f, 3.0f * footprint + 0.015f * sqrt(len2));
                                if (dist >= 2.0f * tol) continue;
                                float w = smoothstep(0.65f, 0.97f, nd) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                                curvedResult += w * float4(brUnpackHalf2x16(v.x), brUnpackHalf2x16(v.y));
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
            if (total <= 1e-5f && (counts.w & 0xffu) > 0u) {
                uint curH = (counts.w & 0xffu) - 1u;
                float4 ph = poses[curH];
                if (ph.z > 0.5f) {
                    float2 off = float2((float(curH) + 0.5f) / 16.0f, frac(float(reversebits(curH)) * 2.3283064365386963e-10f + 1.0f / 32.0f));
                    int2 base = clamp(int2(floor(uv * float2(fine) - off)) - 3, int2(0, 0), fine - 8);
                    float fallbackSpan2 = 2500.0f * stepPx * stepPx;
                    for (int y = 0; y < 8; ++y) {
                        for (int x = 0; x < 8; ++x) {
                            int2 q = base + int2(x, y);
                            uint idx = 2u * (uint(fine.x * fine.y) * curH + uint(q.y * fine.x + q.x));
                            uint4 key = fieldBuf.Load4(idx * 16u);
                            if (key.w == 0u) continue;
                            float3 delta = asfloat(key.xyz) - world;
                            float len2 = dot(delta, delta);
                            float3 sn = normalize(brUnpackUnorm4x8(key.w).xyz * 2.0f - 1.0f);
                            float nd = dot(sn, n);
                            if (nd < 0.50f || len2 > fallbackSpan2) continue;
                            uint4 v = fieldBuf.Load4((idx + 1u) * 16u);
                            float dist = 0.5f * abs(dot(n + sn, delta));
                            float tol = max(0.003f, 4.0f * footprint + 0.02f * sqrt(len2));
                            if (dist >= 2.0f * tol) continue;
                            float w = max(nd, 0.1f) * (1.0f - smoothstep(tol, 2.0f * tol, dist));
                            result += w * float4(brUnpackHalf2x16(v.x), brUnpackHalf2x16(v.y));
                            total += w;
                        }
                    }
                }
            }
            if (total > 1e-5f) result /= total;
        } else {
            float tolerance = max(0.0002f, 2.0f * footprint);
            float2 cell = uv * float2(grid) - 0.5f;
            float2 f = frac(cell);
            float total = 0.0f;
            for (int y = 0; y <= 1; ++y) {
                for (int x = 0; x <= 1; ++x) {
                    int2 q = clamp(int2(floor(cell)) + int2(x, y), int2(0, 0), grid - 1);
                    int2 source = min(int2((float2(q) + 0.5f) / float2(grid) * float2(full)), full - 1);
                    float sd = receiverDepth.Load(int3(source, 0)).r;
                    if (sd >= 1.0f) continue;
                    float3 sn = normalize(2.0f * receiverNormal.Load(int3(source, 0)).xyz - 1.0f);
                    float3 delta = brWorldAt(float2(source), sd, float2(full)) - world;
                    float3 otherPlane;
                    float otherStep;
                    bool commonPlane = havePlane && brReceiverPlane(source, sd, full, world + delta, otherPlane, otherStep);
                    if (commonPlane && dot(otherPlane, sn) < 0.0f) otherPlane = -otherPlane;
                    commonPlane = commonPlane && dot(g, otherPlane) > 0.94f;
                    float planeDistance = commonPlane ? max(abs(dot(g, delta)), abs(dot(otherPlane, delta)))
                                                      : max(abs(dot(n, delta)), abs(dot(sn, delta)));
                    float tol = tolerance + 0.006f * length(delta);
                    float w = (x == 0 ? 1.0f - f.x : f.x) * (y == 0 ? 1.0f - f.y : f.y);
                    w *= smoothstep(0.65f, 0.97f, dot(n, sn)) * (1.0f - smoothstep(tol, 2.0f * tol, planeDistance));
                    result += w * samplesTex.Load(int3(q, 0));
                    total += w;
                }
            }
            if (total > 0.0001f) result /= total;
        }
    }
    reconstructed[uint2(xy)] = result;
}
