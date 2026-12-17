struct Counts {
    vertexCount: u32,
    jointCount: u32,
    packedVertices: u32,
    firstMergedVertex: u32,
}

@group(0) @binding(0) var<storage, read> positions: array<u32>;
@group(0) @binding(1) var<storage, read> skin: array<u32>;
@group(0) @binding(2) var<storage, read> matrices: array<mat4x4f>;
@group(0) @binding(3) var<storage, read_write> outPositions: array<u32>;
@group(0) @binding(4) var<storage, read_write> outNormals: array<u32>;
@group(0) @binding(5) var<uniform> counts: Counts;

fn unpackDirection(xy: u32, zPositive: bool) -> vec3f {
    let f = vec2f(f32(xy & 0xffffu), f32(xy >> 16u)) / 32767.5 - 1.0;
    return vec3f(f, select(-1.0, 1.0, zPositive) * sqrt(max(0.0, 1.0 - dot(f, f))));
}

fn packDirection(v: vec3f) -> u32 {
    let xy = vec2u(clamp(v.xy * 0.5 + 0.5, vec2f(0.0), vec2f(1.0)) * 65535.0 + 0.5);
    return xy.x | (xy.y << 16u);
}

@compute @workgroup_size(64)
fn skinVerticesKernel(@builtin(global_invocation_id) id: vec3u) {
    let vertex = id.x;
    if (vertex >= counts.vertexCount) { return; }
    let packed = counts.packedVertices != 0u;
    let offset = vertex * select(3u, 8u, packed);
    let position = bitcast<vec3f>(vec3u(positions[offset], positions[offset + 1u], positions[offset + 2u]));
    var signs = 0u;
    var normal = vec3f(0.0);
    var tangent = vec3f(0.0);
    if (packed) {
        signs = positions[offset + 3u];
        normal = unpackDirection(positions[offset + 4u], (signs & (2u << 24u)) != 0u);
        tangent = unpackDirection(positions[offset + 5u], (signs & (4u << 24u)) != 0u);
    } else {
        normal = bitcast<vec3f>(vec3u(outNormals[offset], outNormals[offset + 1u], outNormals[offset + 2u]));
    }
    var deformedPosition = vec3f(0.0);
    var deformedNormal = vec3f(0.0);
    var deformedTangent = vec3f(0.0);
    for (var i = 0u; i < 4u; i++) {
        let weight = bitcast<f32>(skin[vertex * 6u + 2u + i]);
        let pair = skin[vertex * 6u + i / 2u];
        let joint = (pair >> ((i % 2u) * 16u)) & 0xffffu;
        if (weight <= 0.0 || joint >= counts.jointCount) { continue; }
        let matrix = matrices[joint];
        deformedPosition += weight * (matrix * vec4f(position, 1.0)).xyz;
        deformedNormal += weight * (matrix * vec4f(normal, 0.0)).xyz;
        if (packed) { deformedTangent += weight * (matrix * vec4f(tangent, 0.0)).xyz; }
    }
    let normalLength = length(deformedNormal);
    if (normalLength > 1e-12) { deformedNormal /= normalLength; }
    let merged = counts.firstMergedVertex != 0xffffffffu;
    let mergedVertex = counts.firstMergedVertex + vertex;
    let positionOffset = select(offset, mergedVertex * 3u, merged);
    for (var i = 0u; i < 3u; i++) { outPositions[positionOffset + i] = bitcast<u32>(deformedPosition[i]); }
    if (packed) {
        let tangentLength = length(deformedTangent);
        if (tangentLength > 1e-12) { deformedTangent /= tangentLength; }
        signs = (signs & ~(6u << 24u)) |
            (select(0u, 2u, deformedNormal.z > 0.0) << 24u) |
            (select(0u, 4u, deformedTangent.z > 0.0) << 24u);
        let normalWord = packDirection(deformedNormal);
        let tangentWord = packDirection(deformedTangent);
        if (merged) {
            let elements = mergedVertex * 6u;
            outNormals[elements] = signs;
            outNormals[elements + 1u] = (normalWord << 16u) | (normalWord >> 16u);
            outNormals[elements + 2u] = (tangentWord << 16u) | (tangentWord >> 16u);
        } else {
            outPositions[offset + 3u] = signs;
            outPositions[offset + 4u] = normalWord;
            outPositions[offset + 5u] = tangentWord;
            outPositions[offset + 6u] = positions[offset + 6u];
            outPositions[offset + 7u] = positions[offset + 7u];
        }
    } else {
        for (var i = 0u; i < 3u; i++) { outNormals[offset + i] = bitcast<u32>(deformedNormal[i]); }
    }
}
