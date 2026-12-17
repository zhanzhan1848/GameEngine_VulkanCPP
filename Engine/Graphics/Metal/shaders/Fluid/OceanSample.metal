#include <metal_stdlib>
using namespace metal;

struct OceanParams {
    float4 metadata;
    float4 currentBounds;
    float4 currents[4];
    float4 waves[4];
    float4 waveInfo[4];
    uint4 counts;
};

kernel void fluid_ocean_sample(device const float2* coordinates [[buffer(0)]],
                               device float* samples [[buffer(1)]],
                               constant OceanParams& params [[buffer(2)]],
                               uint index [[thread_position_in_grid]]) {
    if (index >= params.counts.x) return;
    const float depth = params.metadata.x;
    const float flowX = params.metadata.y;
    const float flowZ = params.metadata.z;
    const float time = params.metadata.w;
    const float2 position0 = coordinates[index];
    const float x = position0.x;
    const float z = position0.y;
    float2 current = float2(flowX, flowZ);
    float2 gradientX = float2(0.0);
    float2 gradientZ = float2(0.0);
    if (params.counts.y != 0u) {
        const float4 bounds = params.currentBounds;
        const float width = bounds.y - bounds.x;
        const float height = bounds.w - bounds.z;
        const float s = clamp((x - bounds.x) / width, 0.0, 1.0);
        const float t = clamp((z - bounds.z) / height, 0.0, 1.0);
        for (uint component = 0u; component < 2u; ++component) {
            const float a = params.currents[0][component];
            const float b = params.currents[1][component];
            const float c = params.currents[2][component];
            const float d = params.currents[3][component];
            current[component] += mix(mix(a, b, s), mix(c, d, s), t);
            if (x >= bounds.x && x <= bounds.y) gradientX[component] = mix(b - a, d - c, t) / width;
            if (z >= bounds.z && z <= bounds.w) gradientZ[component] = mix(c - a, d - b, s) / height;
        }
    }

    float3 position = float3(x, 0.0, z);
    float3 velocity = float3(0.0);
    float dxx = 1.0, dxz = 0.0, dzx = 0.0, dzz = 1.0, dyx = 0.0, dyz = 0.0;
    float totalSteepness = 0.0;
    for (uint i = 0u; i < params.counts.z; ++i) {
        const float4 wave = params.waves[i];
        const float4 waveInfo = params.waveInfo[i];
        const float directionLength = max(1.0e-12, length(wave.zw));
        const float2 direction = wave.zw / directionLength;
        const float k = 6.28318530718 / wave.x;
        const float omega = sqrt(9.81 * k * tanh(k * depth)) + k * dot(current, direction);
        const float phase = k * dot(float2(x, z), direction) - omega * time + waveInfo.y;
        const float c = cos(phase), s = sin(phase);
        const float a = wave.y, b = waveInfo.x * a;
        totalSteepness += b * k;
        if (totalSteepness >= 1.0) return;
        position += float3(b * direction.x * c, a * s, b * direction.y * c);
        velocity += float3(omega * b * direction.x * s, -omega * a * c, omega * b * direction.y * s);
        const float phaseX = k * (direction.x - time * dot(gradientX, direction));
        const float phaseZ = k * (direction.y - time * dot(gradientZ, direction));
        dxx -= b * direction.x * phaseX * s;
        dxz -= b * direction.x * phaseZ * s;
        dzx -= b * direction.y * phaseX * s;
        dzz -= b * direction.y * phaseZ * s;
        dyx += a * phaseX * c;
        dyz += a * phaseZ * c;
    }
    float3 normal = float3(dyz * dzx - dzz * dyx,
                           dzz * dxx - dxz * dzx,
                           dxz * dyx - dxx * dyz);
    normal = normalize(normal);
    const uint outputOffset = index * 9u;
    samples[outputOffset + 0u] = position.x;
    samples[outputOffset + 1u] = position.y;
    samples[outputOffset + 2u] = position.z;
    samples[outputOffset + 3u] = normal.x;
    samples[outputOffset + 4u] = normal.y;
    samples[outputOffset + 5u] = normal.z;
    samples[outputOffset + 6u] = velocity.x;
    samples[outputOffset + 7u] = velocity.y;
    samples[outputOffset + 8u] = velocity.z;
}
