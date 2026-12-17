struct FluidParams {
    cameraPos: vec4f,
    screenParams: vec4f,
    invViewProj: array<vec4f, 4>,
    viewProj: array<vec4f, 4>,
    fluidParams1: vec4f,
    fluidParams2: vec4f,
    fluidParams3: vec4f,
    depthParams: vec4f,
    volumeOriginEnabled: vec4f,
    volumeExtent: vec4f,
    volumeAppearance: vec4f,
};

@group(0) @binding(0) var<uniform> params: FluidParams;
@group(0) @binding(1) var<storage, read> particles: array<vec4f>;
@group(0) @binding(2) var sceneColor: texture_2d<f32>;
@group(0) @binding(3) var sceneDepth: texture_depth_2d;
@group(0) @binding(4) var outputColor: texture_storage_2d<rgba16float, write>;
@group(0) @binding(5) var<storage, read> tileRanges: array<vec2<u32>>;
@group(0) @binding(6) var<storage, read> tileParticleIndices: array<u32>;
@group(0) @binding(7) var<storage, read> extinctionPerMeter: array<f32>;
@group(0) @binding(8) var smokeVolume: texture_3d<f32>;
@group(0) @binding(9) var smokeVolumeSampler: sampler;
@group(0) @binding(10) var smokeMaterial: texture_3d<f32>;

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

fn unprojectH(ndc: vec2f, depth: f32) -> vec4f {
    let clip = vec4f(ndc, depth, 1.0);
    return params.invViewProj[0] * clip.x + params.invViewProj[1] * clip.y +
           params.invViewProj[2] * clip.z + params.invViewProj[3] * clip.w;
}

fn divideHomogeneous(world: vec4f) -> vec3f {
    let fallbackW = select(1.0e-7, -1.0e-7, world.w < 0.0);
    let safeW = select(fallbackW, world.w, abs(world.w) > 1.0e-7);
    return world.xyz / safeW;
}


// Sub-voxel billows sampled in the material coordinates carried by the smoke.
fn smokeHash(p: vec3f) -> f32 {
    let q = fract(p * 0.1031);
    let r = q + vec3f(dot(q, q.yzx + vec3f(33.33,33.33,33.33)));
    return fract((r.x + r.y) * r.z);
}
fn smokeNoise(p: vec3f) -> f32 {
    let i = floor(p);
    let f = fract(p);
    let t = f * f * (vec3f(3.0,3.0,3.0) - 2.0 * f);
    let a = mix(smokeHash(i), smokeHash(i + vec3f(1,0,0)), t.x);
    let b = mix(smokeHash(i + vec3f(0,1,0)), smokeHash(i + vec3f(1,1,0)), t.x);
    let c = mix(smokeHash(i + vec3f(0,0,1)), smokeHash(i + vec3f(1,0,1)), t.x);
    let d = mix(smokeHash(i + vec3f(0,1,1)), smokeHash(i + vec3f(1,1,1)), t.x);
    return mix(mix(a,b,t.y), mix(c,d,t.y), t.z);
}

fn detailedSmokeDensity(density: f32, detail: f32) -> f32 {
    // The transported density sets the outline of dilute wisps. Resolve the
    // sub-voxel relief progressively inside denser, self-shadowing folds.
    let erosion = 0.065 * (1.0 - detail) * (1.0 - detail);
    let brokenUp = max(0.0, density * (0.55 + 1.42 * detail) - erosion);
    let wisp = density * smoothstep(0.002, 0.022, density);
    return mix(wisp, brokenUp, smoothstep(0.006, 0.043, density));
}

fn smokeBillows(position: vec3f, uvw: vec3f) -> f32 {
    let tracer = textureSampleLevel(smokeMaterial, smokeVolumeSampler, uvw, 0.0);
    // Interpolate offsets by smoke mass so empty voxels do not pull folds toward world space.
    if (tracer.w <= 1.0e-5) { return 0.5; }
    let q = (position + tracer.xyz / tracer.w) * 3.15;
    let warp = vec3f(smokeNoise(q * 0.58), smokeNoise(q.yzx * 0.63 + vec3f(7, 3, 11)),
        smokeNoise(q.zxy * 0.67 + vec3f(19, 5, 2))) - vec3f(0.5, 0.5, 0.5);
    let p = q + 1.15 * warp;
    let rotated = vec3f(dot(p, vec3f(0.8, 0.0, 0.6)), dot(p, vec3f(-0.36, 0.8, 0.48)),
        dot(p, vec3f(-0.48, -0.6, 0.64)));
    let billow = 0.48 * smokeNoise(p) + 0.29 * smokeNoise(rotated * 2.13 + vec3f(3, 6, 8)) +
        0.16 * smokeNoise(p.zxy * 4.49 + vec3f(11, 3, 2)) + 0.07 * smokeNoise(rotated.yzx * 9.1);
    return smoothstep(0.26, 0.74, billow);
}

@compute @workgroup_size(8, 8, 1)
fn main(@builtin(global_invocation_id) invocation: vec3u) {
    let pixel = invocation.xy;
    let dimensions = vec2u(params.screenParams.xy);
    if (any(pixel >= dimensions)) { return; }
    let pixelCoord = vec2i(pixel);
    var source = textureLoad(sceneColor, pixelCoord, 0);
    let sceneZ = textureLoad(sceneDepth, pixelCoord, 0);
    let uv = (vec2f(pixel) + vec2f(0.5)) * params.screenParams.zw;
    let ndc = vec2f(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0);
    let nearH = unprojectH(ndc, 0.0);
    let farH = unprojectH(ndc, 1.0);
    let nearPoint = select(params.cameraPos.xyz, divideHomogeneous(nearH), abs(nearH.w) > 1.0e-7);
    let farDelta = select(farH.xyz, divideHomogeneous(farH) - nearPoint, abs(farH.w) > 1.0e-7);
    let ray = normalize(farDelta);
    let origin = nearPoint;
    var sceneDistance = 3.402823e38;
    if (sceneZ < 0.999999) {
        let sceneH = unprojectH(ndc, sceneZ);
        if (abs(sceneH.w) > 1.0e-7) {
            sceneDistance = max(0.0, dot(divideHomogeneous(sceneH) - origin, ray));
        }
    }

    let lightDirection = normalize(vec3f(0.35, 0.8, -0.45));
    if (params.volumeAppearance.w > 0.5) {
        var haze = vec3f(0.41, 0.47, 0.54);
        var studio = mix(haze, vec3f(0.14, 0.20, 0.29), smoothstep(-0.01, 0.46, ray.y));
        if (ray.y < -0.001 && origin.y > 0.0) {
            let distanceToFloor = -origin.y / ray.y;
            let ground = origin.xz + ray.xz * distanceToFloor;
            let lines = abs(fract(ground * 2.0 + vec2f(0.5, 0.5)) - vec2f(0.5, 0.5));
            let width = clamp(0.0035 * distanceToFloor, 0.008, 0.09);
            let grid = (1.0 - smoothstep(0.0, width, min(lines.x, lines.y))) * exp(-0.10 * distanceToFloor);
            var floorColor = vec3f(0.32, 0.39, 0.47) - vec3f(0.042, 0.042, 0.042) * grid;
            if (params.volumeOriginEnabled.w < 0.5) {
                // Basin accent lighting would draw a circular patch under a new plume.
                floorColor += vec3f(0.10, 0.10, 0.09) * exp(-0.13 * dot(ground, ground));
                let coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(ground.x), abs(ground.y)));
                floorColor = mix(floorColor, basinTiles(ground, 0.006), coverage);
            }
            if (params.volumeOriginEnabled.w > 0.5) {
                let floorPoint = vec3f(ground.x, 0.0, ground.y);
                let entry = (params.volumeOriginEnabled.xyz - floorPoint) / lightDirection;
                let exitT = (params.volumeOriginEnabled.xyz + params.volumeExtent.xyz - floorPoint) / lightDirection;
                let lo = min(entry, exitT);
                let hi = max(entry, exitT);
                let start = max(0.0, max(lo.x, max(lo.y, lo.z)));
                let lengthInVolume = min(hi.x, min(hi.y, hi.z)) - start;
                if (lengthInVolume > 0.0) {
                    let spacing = lengthInVolume / 32.0;
                    var tau = 0.0;
                    for (var k = 0u; k < 32u; k += 1u) {
                        let probe = floorPoint + lightDirection * (start + (f32(k) + 0.5) * spacing);
                        let shadowUVW = (probe - params.volumeOriginEnabled.xyz) / params.volumeExtent.xyz;
                        tau += max(0.0, textureSampleLevel(smokeVolume, smokeVolumeSampler, shadowUVW, 0.0).r) * spacing;
                    }
                    floorColor *= 0.54 + 0.46 * exp(-tau * params.volumeAppearance.x);
                }
            }
            studio = mix(floorColor, haze, smoothstep(8.0, 35.0, distanceToFloor));
            sceneDistance = min(sceneDistance, distanceToFloor);
        }
        source = vec4f(studio * 4.5, 1.0);
    }

    if (params.volumeOriginEnabled.w > 0.5) {
        let boxMin = params.volumeOriginEnabled.xyz;
        let boxMax = boxMin + params.volumeExtent.xyz;
        let epsilon = 1.0e-7;
        let nearZeroRay = select(vec3f(epsilon), vec3f(-epsilon), ray < vec3f(0.0));
        let safeRay = select(nearZeroRay, ray, abs(ray) >= vec3f(epsilon));
        let invRay = 1.0 / safeRay;
        let t0 = (boxMin - origin) * invRay;
        let t1 = (boxMax - origin) * invRay;
        let nearBox = min(t0, t1);
        let farBox = max(t0, t1);
        let beginDistance = max(0.0, max(nearBox.x, max(nearBox.y, nearBox.z)));
        let endDistance = min(sceneDistance, min(farBox.x, min(farBox.y, farBox.z)));
        if (endDistance <= beginDistance) {
            textureStore(outputColor, pixelCoord, source);
            return;
        }
        let steps = u32(clamp(params.volumeAppearance.z, 16.0, 192.0));
        let stepLength = (endDistance - beginDistance) / f32(steps);
        let extinctionScale = params.volumeAppearance.x;
        let emissionScale = params.volumeAppearance.y;

        var transmittance = 1.0;
        var radiance = vec3f(0.0);
        let sampleOffset = 0.44 + 0.12 * fract(52.9829189 * fract(dot(vec2f(pixel), vec2f(0.06711056, 0.00583715))));
        for (var step = 0u; step < steps; step += 1u) {
            let distance = beginDistance + (f32(step) + sampleOffset) * stepLength;
            let worldPosition = origin + ray * distance;
            let uvw = clamp((worldPosition - boxMin) / params.volumeExtent.xyz, vec3f(0.0), vec3f(1.0));
            let sampleValue = textureSampleLevel(smokeVolume, smokeVolumeSampler, uvw, 0.0);
            var density = max(0.0, sampleValue.r);
            if (density <= 1.0e-5) { continue; }
            var detail = 1.0;
            if (params.volumeExtent.w > 0.5) {
                detail = smokeBillows(worldPosition, uvw);
                density = detailedSmokeDensity(density, detail);
            }
            let temperature = (sampleValue.g / sampleValue.r) * 65504.0;
            let heat = smoothstep(495.0, 1450.0, (temperature - 293.15) * (0.87 + 0.13 * detail) + 293.15);
            let sigma = density * extinctionScale * (1.0 - 0.36 * heat);
            let opacity = 1.0 - exp(-sigma * stepLength);
            // Cover the whole path to the edge of the simulated volume. Cluster
            // samples near the shaded point to retain surface self-shadowing.
            let lightExit = max((boxMin - worldPosition) / lightDirection, (boxMax - worldPosition) / lightDirection);
            let lightRange = max(0.0, min(lightExit.x, min(lightExit.y, lightExit.z)));
            var shadowDepth = 0.0;
            for (var shadowStep = 0u; shadowStep < 12u; shadowStep += 1u) {
                let interval = f32(shadowStep) / 12.0;
                let nextInterval = interval + 1.0 / 12.0;
                let shadowStepLength = (nextInterval * nextInterval - interval * interval) * lightRange;
                let shadowDistance = interval * interval * lightRange + 0.5 * shadowStepLength;
                let lightUvw = uvw + lightDirection * (shadowDistance / params.volumeExtent.xyz);
                if (any(lightUvw < vec3f(0.0)) || any(lightUvw > vec3f(1.0))) { continue; }
                var lightDensity = textureSampleLevel(smokeVolume, smokeVolumeSampler, lightUvw, 0.0).r;
                if (params.volumeExtent.w > 0.5 && shadowStep < 2u) {
                    let localDetail = smokeBillows(worldPosition + lightDirection * shadowDistance, lightUvw);
                    lightDensity = detailedSmokeDensity(lightDensity, localDetail);
                }
                shadowDepth += max(0.0, lightDensity) * extinctionScale * shadowStepLength;
            }
            let shadow = 0.14 + 0.68 * exp(-0.86 * shadowDepth) + 0.18 * exp(-0.16 * shadowDepth);
            let phase = 0.28 + 0.72 * max(dot(-ray, lightDirection), 0.0);

            let smokeColor = mix(vec3f(0.61, 0.63, 0.65), vec3f(0.72, 0.33, 0.105), heat * 0.42);
            var edgeLighting = 1.0;
            if (params.volumeExtent.w > 0.5) {
                let probeUVW = uvw + lightDirection * (0.095 / params.volumeExtent.xyz);
                let probeDensity = textureSampleLevel(smokeVolume, smokeVolumeSampler, probeUVW, 0.0).x;
                let densityFacing = (sampleValue.x - probeDensity) / (0.035 + sampleValue.x + probeDensity);
                let towardLight = smokeBillows(worldPosition + lightDirection * 0.095, probeUVW);
                let detailWeight = smoothstep(0.007, 0.045, sampleValue.x);
                edgeLighting += clamp(1.25 * densityFacing + 1.4 * detailWeight * (detail - towardLight), -0.40, 0.48);
            }
            let lighting = 0.27 + (1.65 + 1.95 * params.volumeAppearance.w) * phase * shadow * edgeLighting;
            let sootAlbedo = select(1.0, mix(0.90, 0.66, smoothstep(0.02, 0.16, sampleValue.x) * (1.0 - heat)), params.volumeExtent.w > 0.5);
            let smoke = smokeColor * sootAlbedo * lighting * mix(1.0, 2.25, params.volumeAppearance.w);
            let flame = vec3f(1.0, 0.075 + 0.34 * heat, 0.012 + 0.052 * heat * heat) *
                        (pow(heat, 2.7) * emissionScale * 3.0);
            radiance += transmittance * ((smoke + flame) * opacity);
            transmittance *= 1.0 - opacity;
            if (transmittance < 0.015) { break; }
        }
        textureStore(outputColor, pixelCoord, vec4f(source.rgb * transmittance + radiance, source.a));
        return;
    }

    if (params.depthParams.w > 0.5) {
        var opticalDepth = 0.0;
        let tilesX = (u32(dimensions.x) + 15u) / 16u;
        let tileIndex = (u32(pixel.y) / 16u) * tilesX + u32(pixel.x) / 16u;
        let tileRange = tileRanges[tileIndex];
        for (var j = 0u; j < tileRange.y; j += 1u) {
            let i = tileParticleIndices[tileRange.x + j];
            let particle = particles[i];
            let extinction = extinctionPerMeter[i];
            if (extinction <= 0.0) { continue; }
            let radius = select(params.fluidParams1.x, particle.w, particle.w > 0.0);
            let toCenter = origin - particle.xyz;
            let along = dot(toCenter, ray);
            let discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
            if (discriminant < 0.0) { continue; }
            let root = sqrt(discriminant);
            let beginDistance = max(0.0, -along - root);
            let endDistance = min(-along + root, sceneDistance);
            if (endDistance > beginDistance) {
                opticalDepth += (endDistance - beginDistance) * extinction;
            }
        }
        if (opticalDepth <= 0.0) {
            textureStore(outputColor, pixelCoord, source);
            return;
        }
        let transmittance = exp(-opticalDepth);
        let lightDirection = normalize(vec3f(params.fluidParams2.zw, params.fluidParams3.x));
        let phase = 0.25 + 0.75 * max(dot(-ray, lightDirection), 0.0);
        let singleScatter = params.fluidParams3.yzw * (0.25 * phase * (1.0 - transmittance));
        textureStore(outputColor, pixelCoord, vec4f(source.rgb * transmittance + singleScatter, source.a));
        return;
    }

    var nearest = 3.402823e38;
    var smoothDepth = 0.0;
    var smoothThickness = 0.0;
    var totalWeight = 0.0;
    var smoothNormal = vec3f(0.0);
    let tilesX = (u32(dimensions.x) + 15u) / 16u;
    let tileIndex = (u32(pixel.y) / 16u) * tilesX + u32(pixel.x) / 16u;
    let tileRange = tileRanges[tileIndex];
    for (var j = 0u; j < tileRange.y; j += 1u) {
        let i = tileParticleIndices[tileRange.x + j];
        let particle = particles[i];
        let radius = select(params.fluidParams1.x, particle.w, particle.w > 0.0);
        let toCenter = origin - particle.xyz;
        let along = dot(toCenter, ray);
        let discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
        if (discriminant < 0.0) { continue; }
        let root = sqrt(discriminant);
        var hit = -along - root;
        let exitHit = -along + root;
        if (hit <= 0.0) { hit = exitHit; }
        if (hit <= 0.0 || hit >= sceneDistance) { continue; }
        let normal = normalize(origin + ray * hit - particle.xyz);
        let thickness = max(0.0, min(exitHit, sceneDistance) - hit);
        let blendRange = max(0.01, radius * 0.35);
        if (hit < nearest) {
            var retained = 0.0;
            if (totalWeight > 0.0) { retained = exp(-(nearest - hit) / blendRange); }
            totalWeight *= retained;
            smoothDepth *= retained;
            smoothThickness *= retained;
            smoothNormal *= retained;
            nearest = hit;
            smoothDepth += hit;
            smoothThickness += thickness;
            smoothNormal += normal;
            totalWeight += 1.0;
        } else if (hit - nearest < blendRange * 4.0) {
            let weight = exp(-(hit - nearest) / blendRange);
            smoothDepth += hit * weight;
            smoothThickness += thickness * weight;
            smoothNormal += normal * weight;
            totalWeight += weight;
        }
    }
    if (totalWeight <= 0.0) {
        textureStore(outputColor, pixelCoord, source);
        return;
    }

    let hitDistance = smoothDepth / totalWeight;
    let normal = normalize(smoothNormal / totalWeight);
    let thickness = smoothThickness / totalWeight;
    let f0 = pow((params.fluidParams1.w - 1.0) / (params.fluidParams1.w + 1.0), 2.0);
    let fresnel = f0 + (1.0 - f0) * pow(1.0 - clamp(dot(normal, -ray), 0.0, 1.0), 5.0);
    let refractedUv = clamp(uv + normal.xy * 0.018, vec2f(0.0), vec2f(1.0));
    let refractedPixel = min(vec2u(refractedUv * params.screenParams.xy), dimensions - vec2u(1));
    let refractedDepth = textureLoad(sceneDepth, vec2i(refractedPixel), 0);
    var refracted = source.rgb;
    let refractedH = unprojectH(vec2f(refractedUv.x * 2.0 - 1.0, 1.0 - refractedUv.y * 2.0), refractedDepth);
    if (refractedDepth >= 0.999999 || abs(refractedH.w) <= 1.0e-7 ||
        dot(divideHomogeneous(refractedH) - origin, ray) >= hitDistance) {
        refracted = textureLoad(sceneColor, vec2i(refractedPixel), 0).rgb;
    }
    let opacity = 1.0 - exp(-params.fluidParams1.z * max(thickness, 0.0));
    let lightDir = normalize(vec3f(0.35, 0.8, -0.45));
    let reflected = reflect(ray, normal);
    let environment = mix(vec3f(0.12, 0.19, 0.23), vec3f(0.48, 0.68, 0.88), clamp(0.5 + 0.5 * reflected.y, 0.0, 1.0));
    let transmitted = refracted * vec3f(0.32, 0.68, 0.78) + vec3f(0.035, 0.18, 0.22) * (0.25 + 0.75 * max(dot(normal, lightDir), 0.0));
    let halfVector = normalize(lightDir - ray);
    let water = mix(transmitted, environment, fresnel) + vec3f(0.9, 0.95, 1.0) * pow(max(dot(normal, halfVector), 0.0), 48.0) * fresnel;
    textureStore(outputColor, pixelCoord, vec4f(mix(source.rgb, water, opacity), source.a));
}
