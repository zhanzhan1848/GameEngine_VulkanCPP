ByteAddressBuffer positions : register(t0);
ByteAddressBuffer skin : register(t1);
ByteAddressBuffer matrices : register(t2);
RWByteAddressBuffer outPositions : register(u3);
RWByteAddressBuffer outNormals : register(u4);
cbuffer Counts : register(b5) {
    uint vertexCount;
    uint jointCount;
    uint packedVertices;
    uint firstMergedVertex;
};

float3 unpackDirection(uint xy, bool zPositive) {
    const float2 f = float2(xy & 0xffff, xy >> 16) / 32767.5 - 1.0;
    return float3(f, (zPositive ? 1.0 : -1.0) * sqrt(max(0.0, 1.0 - dot(f, f))));
}

uint packDirection(float3 v) {
    const uint2 xy = (uint2)(saturate(v.xy * 0.5 + 0.5) * 65535.0 + 0.5);
    return xy.x | (xy.y << 16);
}

[numthreads(64, 1, 1)]
void skinVerticesKernel(uint3 id : SV_DispatchThreadID) {
    const uint vertex = id.x;
    if (vertex >= vertexCount) return;
    const bool packed = packedVertices != 0;
    const uint offset = vertex * (packed ? 32 : 12);
    const float3 p = asfloat(positions.Load3(offset));
    uint signs = 0;
    float3 n;
    float3 tangent = 0.0;
    if (packed) {
        signs = positions.Load(offset + 12);
        n = unpackDirection(positions.Load(offset + 16), (signs & (2u << 24)) != 0);
        tangent = unpackDirection(positions.Load(offset + 20), (signs & (4u << 24)) != 0);
    } else {
        n = asfloat(outNormals.Load3(offset));
    }
    float3 deformedPosition = 0.0;
    float3 deformedNormal = 0.0;
    float3 deformedTangent = 0.0;
    for (uint i = 0; i < 4; ++i) {
        const float weight = asfloat(skin.Load(vertex * 24 + 8 + i * 4));
        const uint pair = skin.Load(vertex * 24 + (i / 2) * 4);
        const uint joint = (pair >> ((i % 2) * 16)) & 0xffff;
        if (weight <= 0.0 || joint >= jointCount) continue;
        const uint matrixOffset = joint * 64;
        const float3 x = asfloat(matrices.Load3(matrixOffset));
        const float3 y = asfloat(matrices.Load3(matrixOffset + 16));
        const float3 z = asfloat(matrices.Load3(matrixOffset + 32));
        const float3 t = asfloat(matrices.Load3(matrixOffset + 48));
        deformedPosition += weight * (x * p.x + y * p.y + z * p.z + t);
        deformedNormal += weight * (x * n.x + y * n.y + z * n.z);
        if (packed) deformedTangent += weight * (x * tangent.x + y * tangent.y + z * tangent.z);
    }
    const float normalLength = length(deformedNormal);
    if (normalLength > 1e-12) deformedNormal /= normalLength;
    const bool merged = firstMergedVertex != 0xffffffffu;
    const uint mergedVertex = firstMergedVertex + vertex;
    outPositions.Store3(merged ? mergedVertex * 12 : offset, asuint(deformedPosition));
    if (packed) {
        const float tangentLength = length(deformedTangent);
        if (tangentLength > 1e-12) deformedTangent /= tangentLength;
        signs = (signs & ~(6u << 24)) |
            ((deformedNormal.z > 0.0 ? 2u : 0u) << 24) |
            ((deformedTangent.z > 0.0 ? 4u : 0u) << 24);
        const uint normal = packDirection(deformedNormal);
        const uint tangent = packDirection(deformedTangent);
        if (merged) {
            outNormals.Store3(mergedVertex * 24, uint3(signs,
                (normal << 16) | (normal >> 16), (tangent << 16) | (tangent >> 16)));
        } else {
            outPositions.Store3(offset + 12, uint3(signs, normal, tangent));
            outPositions.Store2(offset + 24, positions.Load2(offset + 24));
        }
    } else {
        outNormals.Store3(offset, asuint(deformedNormal));
    }
}
