// Dawn WGSL compute test harness mirroring AnalyticLightVisibility.{comp,metal,comp.hlsl}.
// Total storage buffers = 7 (2 in group 0 + 5 in group 1), strictly <= WebGPU floor of 8.
// #include "Lumen/WorldLightsCommon.wgsl"

struct VisibilityQuery {
    positionBias: vec4<f32>,
    normalReady: vec4<f32>,
    lightDirectional: vec4<f32>,
}

struct PhotometryReceiver {
    position: vec4<f32>,
    normal: vec4<f32>,
}

@group(0) @binding(0) var<storage, read> visQueries: array<VisibilityQuery>;
@group(0) @binding(1) var<storage, read_write> visResults: array<i32>;

@compute @workgroup_size(8, 1, 1)
fn analyticLightVisibility(@builtin(global_invocation_id) id: vec3<u32>) {
    let i = id.x;
    if (i >= arrayLength(&visQueries) || i >= arrayLength(&visResults)) { return; }
    let q = visQueries[i];
    let ready = q.normalReady.w == 1.0;
    var vis: i32;
    if (q.lightDirectional.w == 1.0) {
        vis = wlAnalyticDirectionalVisibility(q.positionBias.xyz, q.normalReady.xyz,
                                              q.lightDirectional.xyz, q.positionBias.w, ready);
    } else {
        vis = wlAnalyticLocalVisibility(q.positionBias.xyz, q.normalReady.xyz,
                                        q.lightDirectional.xyz, q.positionBias.w, ready, 0xffffffffu);
    }
    visResults[i] = vis;
}
