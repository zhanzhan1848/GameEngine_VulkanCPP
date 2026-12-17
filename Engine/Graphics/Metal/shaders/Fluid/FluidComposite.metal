#include <metal_stdlib>
using namespace metal;

struct FluidParams {
    float4 cameraPos;
    float4 screenParams;
    float4 invViewProj[4];
    float4 viewProj[4];
    float4 fluidParams1;
    float4 fluidParams2;
    float4 fluidParams3;
    float4 depthParams;
    float4 volumeOriginEnabled;
    float4 volumeExtent;
    float4 volumeAppearance;
};

float3 basinTiles(float2 ground, float filterWidth) {
    float2 tile = ground * 6.0;
    float width = max(filterWidth, 0.003);
    float2 one = float2(1.0, 1.0);
    float2 high = tile + one * (0.5 * width);
    float2 low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    float2 parity = (abs(2.0 * fract(0.5 * low) - one) - abs(2.0 * fract(0.5 * high) - one)) / width;
    float alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    float joint = 0.028;
    float2 left = low + one * (0.5 * joint);
    float2 right = high + one * (0.5 * joint);
    float2 grout = ((floor(right) - floor(left)) * joint +
        min(fract(right), one * joint) - min(fract(left), one * joint)) / width;
    float enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    float3 enamel = mix(float3(0.44, 0.51, 0.52), float3(0.54, 0.56, 0.53), alternating);
    return mix(float3(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

static float2 sampleSmokeVolume(float3 uvw, texture3d<float, access::sample> volume) {
    constexpr sampler smokeSampler(coord::normalized, filter::linear,
                                   address::clamp_to_edge, mip_filter::none);
    return volume.sample(smokeSampler, uvw).rg;
}

static float4 unprojectH(float2 ndc, float depth, constant FluidParams& p) {
    float4 clip = float4(ndc, depth, 1.0);
    return p.invViewProj[0] * clip.x + p.invViewProj[1] * clip.y +
           p.invViewProj[2] * clip.z + p.invViewProj[3] * clip.w;
}

static float3 divideHomogeneous(float4 world) {
    const float safeW = abs(world.w) > 1.0e-7 ? world.w : (world.w < 0.0 ? -1.0e-7 : 1.0e-7);
    return world.xyz / safeW;
}


// Sub-voxel billows sampled in the material coordinates carried by the smoke.
float smokeHash(float3 p) {
    float3 q = fract(p * 0.1031);
    float3 r = q + float3(dot(q, q.yzx + float3(33.33,33.33,33.33)));
    return fract((r.x + r.y) * r.z);
}
float smokeNoise(float3 p) {
    float3 i = floor(p);
    float3 f = fract(p);
    float3 t = f * f * (float3(3.0,3.0,3.0) - 2.0 * f);
    float a = mix(smokeHash(i), smokeHash(i + float3(1,0,0)), t.x);
    float b = mix(smokeHash(i + float3(0,1,0)), smokeHash(i + float3(1,1,0)), t.x);
    float c = mix(smokeHash(i + float3(0,0,1)), smokeHash(i + float3(1,0,1)), t.x);
    float d = mix(smokeHash(i + float3(0,1,1)), smokeHash(i + float3(1,1,1)), t.x);
    return mix(mix(a,b,t.y), mix(c,d,t.y), t.z);
}

float detailedSmokeDensity(float density, float detail) {
    // The transported density sets the outline of dilute wisps. Resolve the
    // sub-voxel relief progressively inside denser, self-shadowing folds.
    float erosion = 0.065 * (1.0 - detail) * (1.0 - detail);
    float brokenUp = max(0.0, density * (0.55 + 1.42 * detail) - erosion);
    float wisp = density * smoothstep(0.002, 0.022, density);
    return mix(wisp, brokenUp, smoothstep(0.006, 0.043, density));
}

float smokeBillows(float3 position, float3 uvw, texture3d<float, access::sample> material) {
    constexpr sampler linearClamp(coord::normalized, filter::linear, address::clamp_to_edge, mip_filter::none);
    float4 tracer = material.sample(linearClamp, uvw);
    // Interpolate offsets by smoke mass so empty voxels do not pull folds toward world space.
    if (tracer.w <= 1.0e-5) { return 0.5; }
    float3 q = (position + tracer.xyz / tracer.w) * 3.15;
    float3 warp = float3(smokeNoise(q * 0.58), smokeNoise(q.yzx * 0.63 + float3(7, 3, 11)),
        smokeNoise(q.zxy * 0.67 + float3(19, 5, 2))) - float3(0.5, 0.5, 0.5);
    float3 p = q + 1.15 * warp;
    float3 rotated = float3(dot(p, float3(0.8, 0.0, 0.6)), dot(p, float3(-0.36, 0.8, 0.48)),
        dot(p, float3(-0.48, -0.6, 0.64)));
    float billow = 0.48 * smokeNoise(p) + 0.29 * smokeNoise(rotated * 2.13 + float3(3, 6, 8)) +
        0.16 * smokeNoise(p.zxy * 4.49 + float3(11, 3, 2)) + 0.07 * smokeNoise(rotated.yzx * 9.1);
    return smoothstep(0.26, 0.74, billow);
}

kernel void fluid_composite(constant FluidParams& p [[buffer(0)]],
                            device const float4* particles [[buffer(1)]],
                            texture2d<float, access::read> sceneColor [[texture(2)]],
                            texture2d<float, access::read> sceneDepth [[texture(3)]],
                            texture2d<float, access::write> outputColor [[texture(4)]],
                            device const uint2* tileRanges [[buffer(5)]],
                            device const uint* tileParticleIndices [[buffer(6)]],
                            device const float* extinctionPerMeter [[buffer(7)]],
                            texture3d<float, access::sample> smokeVolume [[texture(8)]],
                            texture3d<float, access::sample> smokeMaterial [[texture(10)]],
                            uint2 gid [[thread_position_in_grid]]) {
    if (gid.x >= uint(p.screenParams.x) || gid.y >= uint(p.screenParams.y)) return;
    float4 source = sceneColor.read(gid);
    const float sceneZ = sceneDepth.read(gid).r;
    const float2 uv = (float2(gid) + 0.5) * p.screenParams.zw;
    const float2 ndc = float2(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0);
    const float4 nearH = unprojectH(ndc, 0.0, p);
    const float4 farH = unprojectH(ndc, 1.0, p);
    const float3 nearPoint = abs(nearH.w) > 1.0e-7 ? divideHomogeneous(nearH) : p.cameraPos.xyz;
    const float3 ray = normalize(abs(farH.w) > 1.0e-7
        ? divideHomogeneous(farH) - nearPoint : farH.xyz);
    const float3 origin = nearPoint;
    float sceneDistance = INFINITY;
    if (sceneZ < 0.999999) {
        const float4 sceneH = unprojectH(ndc, sceneZ, p);
        if (abs(sceneH.w) > 1.0e-7) sceneDistance = max(0.0, dot(divideHomogeneous(sceneH) - origin, ray));
    }

    float3 lightDirection = normalize(float3(0.35, 0.8, -0.45));
    if (p.volumeAppearance.w > 0.5) {
        float3 haze = float3(0.41, 0.47, 0.54);
        float3 studio = mix(haze, float3(0.14, 0.20, 0.29), smoothstep(-0.01, 0.46, ray.y));
        if (ray.y < -0.001 && origin.y > 0.0) {
            float distanceToFloor = -origin.y / ray.y;
            float2 ground = origin.xz + ray.xz * distanceToFloor;
            float2 lines = abs(fract(ground * 2.0 + float2(0.5, 0.5)) - float2(0.5, 0.5));
            float width = clamp(0.0035 * distanceToFloor, 0.008, 0.09);
            float grid = (1.0 - smoothstep(0.0, width, min(lines.x, lines.y))) * exp(-0.10 * distanceToFloor);
            float3 floorColor = float3(0.32, 0.39, 0.47) - float3(0.042, 0.042, 0.042) * grid;
            if (p.volumeOriginEnabled.w < 0.5) {
                // Basin accent lighting would draw a circular patch under a new plume.
                floorColor += float3(0.10, 0.10, 0.09) * exp(-0.13 * dot(ground, ground));
                float coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(ground.x), abs(ground.y)));
                floorColor = mix(floorColor, basinTiles(ground, 0.006), coverage);
            }
            if (p.volumeOriginEnabled.w > 0.5) {
                float3 floorPoint = float3(ground.x, 0.0, ground.y);
                float3 entry = (p.volumeOriginEnabled.xyz - floorPoint) / lightDirection;
                float3 exitT = (p.volumeOriginEnabled.xyz + p.volumeExtent.xyz - floorPoint) / lightDirection;
                float3 lo = min(entry, exitT);
                float3 hi = max(entry, exitT);
                float start = max(0.0, max(lo.x, max(lo.y, lo.z)));
                float lengthInVolume = min(hi.x, min(hi.y, hi.z)) - start;
                if (lengthInVolume > 0.0) {
                    float spacing = lengthInVolume / 32.0;
                    float tau = 0.0;
                    for (uint k = 0u; k < 32u; ++k) {
                        float3 probe = floorPoint + lightDirection * (start + (float(k) + 0.5) * spacing);
                        float3 shadowUVW = (probe - p.volumeOriginEnabled.xyz) / p.volumeExtent.xyz;
                        tau += max(0.0, sampleSmokeVolume(shadowUVW, smokeVolume).x) * spacing;
                    }
                    floorColor *= 0.54 + 0.46 * exp(-tau * p.volumeAppearance.x);
                }
            }
            studio = mix(floorColor, haze, smoothstep(8.0, 35.0, distanceToFloor));
            sceneDistance = min(sceneDistance, distanceToFloor);
        }
        source = float4(studio * 4.5, 1.0);
    }

    if (p.volumeOriginEnabled.w > 0.5) {
        const float3 boxMin = p.volumeOriginEnabled.xyz;
        const float3 boxMax = boxMin + p.volumeExtent.xyz;
        const float epsilon = 1.0e-7;
        const float3 nearZeroRay = select(float3(epsilon), float3(-epsilon), ray < 0.0);
        const float3 safeRay = select(nearZeroRay, ray, abs(ray) >= epsilon);
        const float3 invRay = 1.0 / safeRay;
        const float3 t0 = (boxMin - origin) * invRay;
        const float3 t1 = (boxMax - origin) * invRay;
        const float3 nearBox = min(t0, t1);
        const float3 farBox = max(t0, t1);
        const float beginDistance = max(0.0, max(nearBox.x, max(nearBox.y, nearBox.z)));
        const float endDistance = min(sceneDistance, min(farBox.x, min(farBox.y, farBox.z)));
        if (endDistance <= beginDistance) {
            outputColor.write(source, gid);
            return;
        }

        const uint steps = uint(clamp(p.volumeAppearance.z, 16.0, 192.0));
        const float stepLength = (endDistance - beginDistance) / float(steps);
        const float extinctionScale = p.volumeAppearance.x;
        const float emissionScale = p.volumeAppearance.y;

        float transmittance = 1.0;
        float3 radiance = float3(0.0);
        float sampleOffset = 0.44 + 0.12 * fract(52.9829189 * fract(dot(float2(gid), float2(0.06711056, 0.00583715))));
        for (uint step = 0; step < steps; ++step) {
            const float distance = beginDistance + (float(step) + sampleOffset) * stepLength;
            const float3 worldPosition = origin + ray * distance;
            const float3 uvw = clamp((worldPosition - boxMin) / p.volumeExtent.xyz,
                                     float3(0.0), float3(1.0));
            const float2 sample = sampleSmokeVolume(uvw, smokeVolume);
            float density = max(0.0, sample.x);
            if (density <= 1.0e-5) continue;

            float detail = 1.0;
            if (p.volumeExtent.w > 0.5) {
                detail = smokeBillows(worldPosition, uvw, smokeMaterial);
                density = detailedSmokeDensity(density, detail);
            }
            float temperature = (sample.y / sample.x) * 65504.0;
            float heat = smoothstep(495.0, 1450.0, (temperature - 293.15) * (0.87 + 0.13 * detail) + 293.15);
            const float sigma = density * extinctionScale * (1.0 - 0.36 * heat);
            const float opacity = 1.0 - exp(-sigma * stepLength);
            // Cover the whole path to the edge of the simulated volume. Cluster
            // samples near the shaded point to retain surface self-shadowing.
            float3 lightExit = max((boxMin - worldPosition) / lightDirection, (boxMax - worldPosition) / lightDirection);
            float lightRange = max(0.0, min(lightExit.x, min(lightExit.y, lightExit.z)));
            float shadowDepth = 0.0;
            for (uint shadowStep = 0; shadowStep < 12; ++shadowStep) {
                float interval = float(shadowStep) / 12.0;
                float nextInterval = interval + 1.0 / 12.0;
                float shadowStepLength = (nextInterval * nextInterval - interval * interval) * lightRange;
                float shadowDistance = interval * interval * lightRange + 0.5 * shadowStepLength;
                const float3 lightUvw = uvw + lightDirection * (shadowDistance / p.volumeExtent.xyz);
                if (any(lightUvw < 0.0) || any(lightUvw > 1.0)) continue;
                float lightDensity = sampleSmokeVolume(lightUvw, smokeVolume).x;
                if (p.volumeExtent.w > 0.5 && shadowStep < 2u) {
                    float localDetail = smokeBillows(worldPosition + lightDirection * shadowDistance, lightUvw, smokeMaterial);
                    lightDensity = detailedSmokeDensity(lightDensity, localDetail);
                }
                shadowDepth += max(0.0, lightDensity) * extinctionScale * shadowStepLength;
            }
            const float shadow = 0.14 + 0.68 * exp(-0.86 * shadowDepth) + 0.18 * exp(-0.16 * shadowDepth);
            const float phase = 0.28 + 0.72 * max(dot(-ray, lightDirection), 0.0);

            const float3 smokeColor = mix(float3(0.61, 0.63, 0.65),
                                          float3(0.72, 0.33, 0.105), heat * 0.42);
            float edgeLighting = 1.0;
            if (p.volumeExtent.w > 0.5) {
                float3 probeUVW = uvw + lightDirection * (0.095 / p.volumeExtent.xyz);
                float probeDensity = sampleSmokeVolume(probeUVW, smokeVolume).x;
                float densityFacing = (sample.x - probeDensity) / (0.035 + sample.x + probeDensity);
                float towardLight = smokeBillows(worldPosition + lightDirection * 0.095, probeUVW, smokeMaterial);
                float detailWeight = smoothstep(0.007, 0.045, sample.x);
                edgeLighting += clamp(1.25 * densityFacing + 1.4 * detailWeight * (detail - towardLight), -0.40, 0.48);
            }
            const float lighting = 0.27 + (1.65 + 1.95 * p.volumeAppearance.w) * phase * shadow * edgeLighting;
            float sootAlbedo = p.volumeExtent.w > 0.5 ? mix(0.90, 0.66, smoothstep(0.02, 0.16, sample.x) * (1.0 - heat)) : 1.0;
            const float3 smoke = smokeColor * sootAlbedo * lighting * mix(1.0, 2.25, p.volumeAppearance.w);
            const float3 flame = float3(1.0, 0.075 + 0.34 * heat, 0.012 + 0.052 * heat * heat) *
                                 (pow(heat, 2.7) * emissionScale * 3.0);
            radiance += transmittance * ((smoke + flame) * opacity);
            transmittance *= 1.0 - opacity;
            if (transmittance < 0.015) break;
        }
        outputColor.write(float4(source.rgb * transmittance + radiance, source.a), gid);
        return;
    }

    if (p.depthParams.w > 0.5) {
        float opticalDepth = 0.0;
        const uint tilesX = (uint(p.screenParams.x) + 15u) / 16u;
        const uint tileIndex = (gid.y / 16u) * tilesX + gid.x / 16u;
        const uint2 tileRange = tileRanges[tileIndex];
        for (uint j = 0; j < tileRange.y; ++j) {
            const uint i = tileParticleIndices[tileRange.x + j];
            const float4 particle = particles[i];
            const float extinction = extinctionPerMeter[i];
            if (extinction <= 0.0) continue;
            const float radius = particle.w > 0.0 ? particle.w : p.fluidParams1.x;
            const float3 toCenter = origin - particle.xyz;
            const float along = dot(toCenter, ray);
            const float discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
            if (discriminant < 0.0) continue;
            const float root = sqrt(discriminant);
            const float beginDistance = max(0.0, -along - root);
            const float endDistance = min(-along + root, sceneDistance);
            if (endDistance > beginDistance)
                opticalDepth += (endDistance - beginDistance) * extinction;
        }
        if (opticalDepth <= 0.0) {
            outputColor.write(source, gid);
            return;
        }
        const float transmittance = exp(-opticalDepth);
        const float3 lightDirection = normalize(float3(p.fluidParams2.zw, p.fluidParams3.x));
        const float phase = 0.25 + 0.75 * max(dot(-ray, lightDirection), 0.0);
        const float3 singleScatter = p.fluidParams3.yzw * (0.25 * phase * (1.0 - transmittance));
        outputColor.write(float4(source.rgb * transmittance + singleScatter, source.a), gid);
        return;
    }

    float nearest = INFINITY;
    float smoothDepth = 0.0;
    float smoothThickness = 0.0;
    float totalWeight = 0.0;
    float3 smoothNormal = float3(0.0);
    const uint tilesX = (uint(p.screenParams.x) + 15u) / 16u;
    const uint tileIndex = (gid.y / 16u) * tilesX + gid.x / 16u;
    const uint2 tileRange = tileRanges[tileIndex];
    for (uint j = 0; j < tileRange.y; ++j) {
        const uint i = tileParticleIndices[tileRange.x + j];
        const float4 particle = particles[i];
        const float radius = particle.w > 0.0 ? particle.w : p.fluidParams1.x;
        const float3 toCenter = origin - particle.xyz;
        const float along = dot(toCenter, ray);
        const float discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
        if (discriminant < 0.0) continue;
        const float root = sqrt(discriminant);
        float hit = -along - root;
        const float exitHit = -along + root;
        if (hit <= 0.0) hit = exitHit;
        if (hit <= 0.0 || hit >= sceneDistance) continue;
        const float3 normal = normalize(origin + ray * hit - particle.xyz);
        const float thickness = max(0.0, min(exitHit, sceneDistance) - hit);
        const float blendRange = max(0.01, radius * 0.35);
        if (hit < nearest) {
            const float retained = totalWeight > 0.0 ? exp(-(nearest - hit) / blendRange) : 0.0;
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
            const float weight = exp(-(hit - nearest) / blendRange);
            smoothDepth += hit * weight;
            smoothThickness += thickness * weight;
            smoothNormal += normal * weight;
            totalWeight += weight;
        }
    }
    if (totalWeight <= 0.0) {
        outputColor.write(source, gid);
        return;
    }

    const float hitDistance = smoothDepth / totalWeight;
    const float3 normal = normalize(smoothNormal / totalWeight);
    const float thickness = smoothThickness / totalWeight;
    const float f0 = pow((p.fluidParams1.w - 1.0) / (p.fluidParams1.w + 1.0), 2.0);
    const float fresnel = f0 + (1.0 - f0) * pow(1.0 - clamp(dot(normal, -ray), 0.0, 1.0), 5.0);
    const float2 refractedUv = clamp(uv + normal.xy * 0.018, 0.0, 1.0);
    const uint2 refractedPixel = min(uint2(refractedUv * p.screenParams.xy),
                                     uint2(p.screenParams.xy) - 1);
    const float refractedDepth = sceneDepth.read(refractedPixel).r;
    float3 refracted = source.rgb;
    const float4 refractedH = unprojectH(float2(refractedUv.x * 2.0 - 1.0, 1.0 - refractedUv.y * 2.0), refractedDepth, p);
    if (refractedDepth >= 0.999999 || abs(refractedH.w) <= 1.0e-7 ||
        dot(divideHomogeneous(refractedH) - origin, ray) >= hitDistance)
        refracted = sceneColor.read(refractedPixel).rgb;
    const float opacity = 1.0 - exp(-p.fluidParams1.z * max(thickness, 0.0));
    const float3 lightDir = normalize(float3(0.35, 0.8, -0.45));
    const float3 reflected = reflect(ray, normal);
    const float3 environment = mix(float3(0.12, 0.19, 0.23), float3(0.48, 0.68, 0.88), clamp(0.5 + 0.5 * reflected.y, 0.0, 1.0));
    const float3 transmitted = refracted * float3(0.32, 0.68, 0.78) + float3(0.035, 0.18, 0.22) * (0.25 + 0.75 * max(dot(normal, lightDir), 0.0));
    const float3 halfVector = normalize(lightDir - ray);
    const float3 water = mix(transmitted, environment, fresnel) + float3(0.9, 0.95, 1.0) * pow(max(dot(normal, halfVector), 0.0), 48.0) * fresnel;
    outputColor.write(float4(mix(source.rgb, water, opacity), source.a), gid);
}
