// Shared SMAT v1 material table footer helper for D3D12 HLSL 2021.
// Exact port of Engine/Graphics/Vulkan/shaders/Nanite/WorldSurfaceMaterial.wgsl.
#ifndef PRIMAL_D3D12_WORLD_SURFACE_MATERIAL_HLSLI
#define PRIMAL_D3D12_WORLD_SURFACE_MATERIAL_HLSLI

uint smatRecord(ByteAddressBuffer words, uint id) {
    uint bytes = 0u;
    words.GetDimensions(bytes);
    uint n = bytes / 4u;
    if (n < 4u || words.Load((n - 4u) * 4u) != 0x534d4154u ||
        words.Load((n - 3u) * 4u) != 1u || id >= words.Load((n - 2u) * 4u))
        return 0u;
    uint r = words.Load((n - 1u) * 4u) + 12u * id;
    if (r + 12u > n - 4u || (words.Load(r * 4u) & 1u) == 0u) return 0u;
    return r;
}

float4 smatTexel(ByteAddressBuffer words, uint offset, int2 pixel, int2 size) {
    int2 p = ((pixel % size) + size) % size;
    uint packed = words.Load((offset + uint(p.y * size.x + p.x)) * 4u);
    float4 c = float4(float(packed & 255u), float((packed >> 8u) & 255u),
                      float((packed >> 16u) & 255u), float((packed >> 24u) & 255u)) * (1.0f / 255.0f);
    float3 lo = c.rgb * (1.0f / 12.92f);
    float3 hi = pow(max((c.rgb + 0.055f) / 1.055f, float3(0.0f, 0.0f, 0.0f)), float3(2.4f, 2.4f, 2.4f));
    float3 rgb = float3(
        c.r > 0.04045f ? hi.r : lo.r,
        c.g > 0.04045f ? hi.g : lo.g,
        c.b > 0.04045f ? hi.b : lo.b);
    return float4(rgb, c.a);
}

float4 smatTexture(ByteAddressBuffer words, uint field, float2 uv) {
    uint offset = words.Load(field * 4u);
    int2 size = int2(int(words.Load((field + 1u) * 4u)), int(words.Load((field + 2u) * 4u)));
    if (size.x == 0 || size.y == 0) return float4(1.0f, 1.0f, 1.0f, 1.0f);
    float2 pixel = frac(uv) * float2(size) - 0.5f;
    int2 p = int2(floor(pixel));
    float2 w = frac(pixel);
    return lerp(lerp(smatTexel(words, offset, p, size), smatTexel(words, offset, p + int2(1, 0), size), w.x),
                lerp(smatTexel(words, offset, p + int2(0, 1), size), smatTexel(words, offset, p + int2(1, 1), size), w.x),
                w.y);
}

bool smatCovered(ByteAddressBuffer words, uint r, float2 uv) {
    if (r == 0u || (words.Load(r * 4u) & 2u) == 0u) return true;
    return asfloat(words.Load((r + 4u) * 4u)) * smatTexture(words, r + 9u, uv).a >=
           asfloat(words.Load((r + 5u) * 4u));
}

float3 smatEmission(ByteAddressBuffer words, uint r, float2 uv, bool frontFacing) {
    if (r == 0u || (!frontFacing && (words.Load(r * 4u) & 4u) == 0u))
        return float3(0.0f, 0.0f, 0.0f);
    float3 base = float3(
        asfloat(words.Load((r + 1u) * 4u)),
        asfloat(words.Load((r + 2u) * 4u)),
        asfloat(words.Load((r + 3u) * 4u)));
    return base * smatTexture(words, r + 6u, uv).rgb;
}

#endif // PRIMAL_D3D12_WORLD_SURFACE_MATERIAL_HLSLI
