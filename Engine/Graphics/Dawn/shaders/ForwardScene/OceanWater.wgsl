struct ViewData {
    viewProjection: mat4x4<f32>,
    invViewProjection: mat4x4<f32>,
    previousViewProjection: mat4x4<f32>,
};

struct SceneData {
    model: mat4x4<f32>,
    lightPos: vec4<f32>,
    lightColor: vec4<f32>,
    reflectionPlane: vec4<f32>,
    reflectionPlane2: vec4<f32>,
    reflectionPlane3: vec4<f32>,
    previousModel: mat4x4<f32>,
    jitter: vec2<f32>,
    previousJitter: vec2<f32>,
    time: f32,
    _timePad: f32,
    viewPos: vec4<f32>,
    shadowMatrix0: mat4x4<f32>,
    shadowMatrix1: mat4x4<f32>,
    shadowMatrix2: mat4x4<f32>,
    shadowMatrix3: mat4x4<f32>,
    shadowParams: vec4<f32>,
    ambientLight: vec4<f32>,
};

struct PCGPushConsts {
    transform: mat4x4<f32>,
    use_instances: u32,
    _pad0: u32,
    _pad1: u32,
    _pad2: u32,
};

@group(0) @binding(0) var<uniform> viewData: ViewData;
@group(0) @binding(1) var<uniform> sceneData: SceneData;
@group(2) @binding(0) var<uniform> pushConsts: PCGPushConsts;

struct VSOut {
    @builtin(position) position: vec4<f32>,
    @location(0) worldPos: vec3<f32>,
    @location(1) worldNormal: vec3<f32>,
    @location(2) shadowPos0: vec4<f32>,
    @location(3) @interpolate(flat) liquidSurface: u32,
    @location(4) thickness: f32,
};

fn unpackNormal(packed: u32, colorTSign: u32) -> vec3<f32> {
    let nx = f32(packed & 0xFFFFu) * (2.0 / 65535.0) - 1.0;
    let ny = f32((packed >> 16u) & 0xFFFFu) * (2.0 / 65535.0) - 1.0;
    let d = nx * nx + ny * ny;
    let signBits = (colorTSign >> 24u) & 0xFFu;
    let normalSign = select(-1.0, 1.0, (signBits & 2u) != 0u);
    return normalize(vec3<f32>(nx, ny, sqrt(max(0.0, 1.0 - min(1.0, d))) * normalSign));
}

@vertex
fn vertexMain(
    @location(0) position: vec3<f32>,
    @location(1) colorTSign: u32,
    @location(2) packedNormal: u32,
    @location(3) packedTangent: u32,
    @location(4) uv: vec2<f32>,
) -> VSOut {
    let world = pushConsts.transform * vec4<f32>(position, 1.0);
    let normalMatrix = mat3x3<f32>(pushConsts.transform[0].xyz,
                                   pushConsts.transform[1].xyz,
                                   pushConsts.transform[2].xyz);
    var out: VSOut;
    out.position = viewData.viewProjection * world;
    out.worldPos = world.xyz;
    out.worldNormal = normalize(normalMatrix * unpackNormal(packedNormal, colorTSign));
    out.shadowPos0 = sceneData.shadowMatrix0 * world;
    out.liquidSurface = pushConsts._pad0;
    out.thickness = uv.x;
    return out;
}

fn distributionGGX(n: vec3<f32>, h: vec3<f32>, roughness: f32) -> f32 {
    let a = roughness * roughness;
    let a2 = a * a;
    let nDotH = max(dot(n, h), 0.0);
    let denom = nDotH * nDotH * (a2 - 1.0) + 1.0;
    return a2 / (3.14159265359 * denom * denom + 0.0001);
}

fn geometrySchlickGGX(nDotV: f32, roughness: f32) -> f32 {
    let r = roughness + 1.0;
    let k = (r * r) / 8.0;
    return nDotV / (nDotV * (1.0 - k) + k);
}

fn geometrySmith(n: vec3<f32>, v: vec3<f32>, l: vec3<f32>, roughness: f32) -> f32 {
    let nDotV = max(dot(n, v), 0.0);
    let nDotL = max(dot(n, l), 0.0);
    return geometrySchlickGGX(nDotV, roughness) * geometrySchlickGGX(nDotL, roughness);
}

fn fresnelSchlick(cosTheta: f32, f0: vec3<f32>) -> vec3<f32> {
    return f0 + (vec3<f32>(1.0) - f0) * pow(clamp(1.0 - cosTheta, 0.0, 1.0), 5.0);
}

fn basinTiles(ground: vec2f, filterWidth: f32) -> vec3f {
    let tile = ground * 6.0;
    let width = max(filterWidth, 0.003);
    let one = vec2f(1.0, 1.0);
    let high = tile + one * (0.5 * width);
    let low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    let parity = (abs(2.0 * fract(0.5 * low) - one) - abs(2.0 * fract(0.5 * high) - one)) / width;
    let alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    let joint = 0.028;
    let left = low + one * (0.5 * joint);
    let right = high + one * (0.5 * joint);
    let grout = ((floor(right) - floor(left)) * joint +
        min(fract(right), one * joint) - min(fract(left), one * joint)) / width;
    let enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    let enamel = mix(vec3f(0.44, 0.51, 0.52), vec3f(0.54, 0.56, 0.53), alternating);
    return mix(vec3f(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

fn waterTransmission(position: vec3f, normal: vec3f, toEye: vec3f, thickness: f32, curvature: f32, normalFootprint: f32, studio: bool) -> vec3f {
     let inside = refract(-toEye, normal, 0.7502);
     // Refract through both interfaces. A flat sheet has parallel faces;
    // a rounded drop bends the exit normal according to its measured curvature.
    let cosine = max(0.20, -dot(normal, inside));
    let rounded = clamp(0.5 * thickness * curvature, 0.0, 1.0);
    let path = min(thickness * mix(1.0 / cosine, cosine, rounded), 3.0);
    let exitPoint = position + inside * path;
    let exitNormal = normalize(mix(-normal, normal + 2.0 * cosine * inside, rounded));
    let outgoing = refract(inside, -exitNormal, 1.333);
    let floorHit = exitPoint.xz + outgoing.xz * max(exitPoint.y, 0.0) / max(-outgoing.y, 0.02);
     let transmission = exp(-vec3f(2.2, 0.67, 0.42) * path);
     var backing = vec3f(1.60, 1.95, 2.10);
     if (studio) {
        backing = mix(vec3f(1.60, 1.95, 2.10), vec3f(0.68, 0.93, 1.34), smoothstep(-0.04, 0.40, outgoing.y));
        let coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(floorHit.x), abs(floorHit.y)));
        backing = mix(backing, basinTiles(floorHit, 0.008 + 6.0 * normalFootprint * (path + max(exitPoint.y, 0.0) / max(outgoing.y * outgoing.y, 0.025))) * 4.5, coverage * (1.0 - smoothstep(-0.09, 0.0, outgoing.y)));
     }
     return backing * transmission + vec3f(0.11, 0.29, 0.32) * (vec3f(1.0, 1.0, 1.0) - transmission);
 }

 fn softboxReflection(direction: vec3<f32>, center: vec3<f32>,
                     halfWidth: f32, halfHeight: f32) -> f32 {
    let centerDot = dot(direction, center);
    if (centerDot <= 0.0) { return 0.0; }
    let axisX = normalize(cross(vec3<f32>(0.0, 1.0, 0.0), center));
    let axisY = normalize(cross(axisX, center));
    let u = dot(direction, axisX) / centerDot;
    let v = dot(direction, axisY) / centerDot;
    let edgeX = 1.0 - smoothstep(halfWidth * 0.68, halfWidth, abs(u));
    let edgeY = 1.0 - smoothstep(halfHeight * 0.68, halfHeight, abs(v));
    return edgeX * edgeY;
}

fn sampleLiquidEnvironment(directionInput: vec3<f32>) -> vec3<f32> {
    let direction = normalize(directionInput);
    let skyBlend = smoothstep(-0.12, 0.08, direction.y);
    let skyHeight = smoothstep(0.08, 0.92, direction.y);
    let horizon = vec3<f32>(1.70, 1.88, 2.05);
    let zenith = vec3<f32>(0.92, 1.18, 1.46);
    let ground = vec3<f32>(0.32, 0.37, 0.40);
    var environment = mix(ground, mix(horizon, zenith, skyHeight), skyBlend);
    environment += vec3<f32>(13.4, 13.1, 12.6) * softboxReflection(
        direction, normalize(vec3<f32>(0.0, 0.45, 0.89)), 0.85, 0.40);
    environment += vec3<f32>(6.6, 6.9, 7.2) * softboxReflection(
        direction, normalize(vec3<f32>(0.65, 0.55, -0.52)), 0.46, 0.38);
    return environment;
}

@fragment
fn fragmentMain(in: VSOut) -> @location(0) vec4<f32> {
    let t = sceneData.time;
    let liquidSurface = in.liquidSurface != 0u;
    let dpX = dpdx(in.worldPos);
    let dpY = dpdy(in.worldPos);
    let curvature = (dot(dpdx(in.worldNormal), dpX) + dot(dpdy(in.worldNormal), dpY)) /
        max(dot(dpX, dpX) + dot(dpY, dpY), 1.0e-10);
    let normalFootprint = max(length(dpdx(in.worldNormal)), length(dpdy(in.worldNormal)));
    if (liquidSurface) {
        let view = normalize(sceneData.viewPos.xyz - in.worldPos);
        let surfaceNormal = normalize(in.worldNormal);
        let facing = surfaceNormal * sign(dot(surfaceNormal, view) + 1.0e-7);
        let cosine = clamp(dot(facing, view), 0.0, 1.0);
        let reflectance = 0.0204 + 0.9796 * pow(1.0 - cosine, 5.0);
        let reflected = sampleLiquidEnvironment(reflect(-view, facing));
        let transmitted = waterTransmission(in.worldPos, facing, view, in.thickness, curvature, normalFootprint, in.liquidSurface == 3u);
        var radiance = mix(transmitted, reflected, reflectance);
        if (in.liquidSurface == 1u) {
            let light = normalize(sceneData.lightPos.xyz);
            let halfway = normalize(view + light);
            let spec = distributionGGX(facing, halfway, 0.14) * geometrySmith(facing, view, light, 0.14);
            let fresnelLight = 0.0204 + 0.9796 * pow(1.0 - clamp(dot(view, halfway), 0.0, 1.0), 5.0);
            radiance += sceneData.lightColor.rgb * fresnelLight * spec / max(4.0 * cosine, 0.001);
        }
        return vec4f(radiance, 1.0);
    }
    let waveNormal = vec3<f32>(
        sin(in.worldPos.x * 2.0 + t * 1.5) * cos(in.worldPos.z * 1.8 + t * 1.2) * 0.15,
        1.0,
        cos(in.worldPos.x * 1.6 + t * 1.8) * sin(in.worldPos.z * 2.2 + t * 1.0) * 0.15);
    let n = normalize(in.worldNormal + waveNormal);
    let v = normalize(sceneData.viewPos.xyz - in.worldPos);
    let l = normalize(sceneData.lightPos.xyz);
    let h = normalize(v + l);
    let fresnel = pow(1.0 - max(dot(v, n), 0.0), 3.0);
    let shallowColor = vec3<f32>(0.1, 0.6, 0.7);
    let deepColor = vec3<f32>(0.02, 0.1, 0.3);
    let waterColor = mix(shallowColor, deepColor, fresnel);
    let opacity = mix(0.4, 0.95, fresnel);
    let roughness = 0.05;
    let metallic = 0.0;
    let f0 = mix(vec3<f32>(0.04), waterColor, metallic);
    let ndf = distributionGGX(n, h, roughness);
    let geometry = geometrySmith(n, v, l, roughness);
    let f = fresnelSchlick(max(dot(h, v), 0.0), f0);
    let denominator = 4.0 * max(dot(n, v), 0.0) * max(dot(n, l), 0.0) + 0.0001;
    let specular = (ndf * geometry * f) / denominator;
    let kS = f;
    let kD = (vec3<f32>(1.0) - kS) * (1.0 - metallic);
    let nDotL = max(dot(n, l), 0.0);
    let lo = (kD * waterColor / 3.14159265359 + specular) * sceneData.lightColor.rgb * nDotL;

    var shadow = 1.0;
    let sp0 = in.shadowPos0.xyz / in.shadowPos0.w;
    var shadowUV = sp0.xy * 0.5 + vec2<f32>(0.5);
    shadowUV.y = 1.0 - shadowUV.y;
    if (sp0.z > 0.0 && sp0.z < 1.0 && shadowUV.x > 0.0 && shadowUV.x < 1.0 &&
        shadowUV.y > 0.0 && shadowUV.y < 1.0) {
        shadow = 0.5 + 0.5 * select(0.0, 1.0, sp0.z >= 0.005);
    }

    var color = vec3<f32>(0.03) * waterColor + lo * shadow;
    color = color / (color + vec3<f32>(1.0));
    color = pow(color, vec3<f32>(1.0 / 2.2));
    return vec4<f32>(color, opacity);
}
