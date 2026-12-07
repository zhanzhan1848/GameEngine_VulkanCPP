// Dawn WGSL compute photometry test harness (Point/Spot/Rect + 65/256 lights).
// Total storage buffers = 7 (2 in group 0 + 5 in group 1), strictly <= WebGPU floor of 8.
// #include "Lumen/WorldLightsCommon.wgsl"

struct PhotometryReceiver {
    position: vec4<f32>,
    normal: vec4<f32>,
}

@group(0) @binding(0) var<storage, read> photReceivers: array<PhotometryReceiver>;
@group(0) @binding(1) var<storage, read_write> photResults: array<vec4<f32>>;

@compute @workgroup_size(8, 1, 1)
fn analyticLightPhotometry(@builtin(global_invocation_id) id: vec3<u32>) {
    let i = id.x;
    if (i >= arrayLength(&photReceivers) || i >= arrayLength(&photResults)) { return; }
    let r = photReceivers[i];
    let n = normalize(r.normal.xyz);
    var irradiance = vec3<f32>(0.0);
    let lightCount = wlAnalyticCount();
    for (var li = 0u; li < lightCount; li++) {
        let sampleCount = wlLightSampleCount(li);
        for (var s = 0u; s < sampleCount; s++) {
            let sample = wlSampleLightBVH(li, s, r.position.xyz, n);
            if (sample.valid) {
                irradiance += sample.incoming * max(dot(n, sample.L), 0.0);
            }
        }
    }
    photResults[i] = vec4<f32>(irradiance, f32(lightCount));
}
