struct OceanParams {
    metadata: vec4<f32>,
    currentBounds: vec4<f32>,
    currents: array<vec4<f32>, 4>,
    waves: array<vec4<f32>, 4>,
    waveInfo: array<vec4<f32>, 4>,
    counts: vec4<u32>,
};
@group(0) @binding(0) var<storage, read> coordinates: array<vec2<f32>>;
@group(0) @binding(1) var<storage, read_write> samples: array<f32>;
@group(0) @binding(2) var<storage, read> params: OceanParams;

@compute @workgroup_size(64, 1, 1)
fn main(@builtin(global_invocation_id) gid: vec3<u32>) {
    let index = gid.x;
    if (index >= params.counts.x) { return; }
    let depth = params.metadata.x;
    let flowX = params.metadata.y;
    let flowZ = params.metadata.z;
    let time = params.metadata.w;
    let x = coordinates[index].x;
    let z = coordinates[index].y;
    var current = vec2<f32>(flowX, flowZ);
    var gradientX = vec2<f32>(0.0);
    var gradientZ = vec2<f32>(0.0);
    if (params.counts.y != 0u) {
        let bounds = params.currentBounds;
        let width = bounds.y - bounds.x;
        let height = bounds.w - bounds.z;
        let s = clamp((x - bounds.x) / width, 0.0, 1.0);
        let t = clamp((z - bounds.z) / height, 0.0, 1.0);
        for (var component = 0u; component < 2u; component += 1u) {
            let a = params.currents[0][component];
            let b = params.currents[1][component];
            let c = params.currents[2][component];
            let d = params.currents[3][component];
            current[component] += mix(mix(a, b, s), mix(c, d, s), t);
            if (x >= bounds.x && x <= bounds.y) { gradientX[component] = mix(b - a, d - c, t) / width; }
            if (z >= bounds.z && z <= bounds.w) { gradientZ[component] = mix(c - a, d - b, s) / height; }
        }
    }
    var position = vec3<f32>(x, 0.0, z);
    var velocity = vec3<f32>(0.0);
    var dxx = 1.0; var dxz = 0.0; var dzx = 0.0; var dzz = 1.0;
    var dyx = 0.0; var dyz = 0.0; var totalSteepness = 0.0;
    for (var i = 0u; i < params.counts.z; i += 1u) {
        let wave = params.waves[i];
        let info = params.waveInfo[i];
        let direction = normalize(wave.zw);
        let k = 6.28318530718 / wave.x;
        let omega = sqrt(9.81 * k * tanh(k * depth)) + k * dot(current, direction);
        let phase = k * dot(vec2<f32>(x, z), direction) - omega * time + info.y;
        let c = cos(phase); let sn = sin(phase);
        let a = wave.y; let b = info.x * a;
        totalSteepness += b * k;
        if (totalSteepness >= 1.0) { return; }
        position += vec3<f32>(b * direction.x * c, a * sn, b * direction.y * c);
        velocity += vec3<f32>(omega * b * direction.x * sn, -omega * a * c, omega * b * direction.y * sn);
        let phaseX = k * (direction.x - time * dot(gradientX, direction));
        let phaseZ = k * (direction.y - time * dot(gradientZ, direction));
        dxx -= b * direction.x * phaseX * sn;
        dxz -= b * direction.x * phaseZ * sn;
        dzx -= b * direction.y * phaseX * sn;
        dzz -= b * direction.y * phaseZ * sn;
        dyx += a * phaseX * c;
        dyz += a * phaseZ * c;
    }
    let normal = normalize(vec3<f32>(dyz * dzx - dzz * dyx, dzz * dxx - dxz * dzx, dxz * dyx - dxx * dyz));
    let output = index * 9u;
    samples[output + 0u] = position.x; samples[output + 1u] = position.y; samples[output + 2u] = position.z;
    samples[output + 3u] = normal.x; samples[output + 4u] = normal.y; samples[output + 5u] = normal.z;
    samples[output + 6u] = velocity.x; samples[output + 7u] = velocity.y; samples[output + 8u] = velocity.z;
}
