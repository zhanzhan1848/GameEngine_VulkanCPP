cbuffer FluidParams : register(b0) {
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
// D3D12 storage-buffer SRVs are raw. Byte offsets follow the GpuParticle
// and GpuTileRange upload layouts in FluidRenderPass.
ByteAddressBuffer particles : register(t1);
Texture2D<float4> sceneColor : register(t2);
Texture2D<float> sceneDepth : register(t3);
RWTexture2D<float4> outputColor : register(u4);
ByteAddressBuffer tileRanges : register(t5);
ByteAddressBuffer tileParticleIndices : register(t6);
ByteAddressBuffer extinctionPerMeter : register(t7);
Texture3D<float2> smokeVolume : register(t8);
SamplerState smokeVolumeSampler : register(s9);
Texture3D<float4> smokeMaterial : register(t10);

float3 basinTiles(float2 ground, float filterWidth) {
    float2 tile = ground * 6.0;
    float width = max(filterWidth, 0.003);
    float2 one = float2(1.0, 1.0);
    float2 high = tile + one * (0.5 * width);
    float2 low = tile - one * (0.5 * width);
    // Integrate the checker and the narrow grout over the projected pixel.
    float2 parity = (abs(2.0 * frac(0.5 * low) - one) - abs(2.0 * frac(0.5 * high) - one)) / width;
    float alternating = clamp(0.5 - 0.5 * parity.x * parity.y, 0.0, 1.0);
    float joint = 0.028;
    float2 left = low + one * (0.5 * joint);
    float2 right = high + one * (0.5 * joint);
    float2 grout = ((floor(right) - floor(left)) * joint +
        min(frac(right), one * joint) - min(frac(left), one * joint)) / width;
    float enamelCoverage = clamp((1.0 - grout.x) * (1.0 - grout.y), 0.0, 1.0);
    float3 enamel = lerp(float3(0.44, 0.51, 0.52), float3(0.54, 0.56, 0.53), alternating);
    return lerp(float3(0.29, 0.35, 0.36), enamel, enamelCoverage);
}

float4 UnprojectH(float2 ndc, float depth) {
    float4 clip = float4(ndc, depth, 1.0);
    return invViewProj[0] * clip.x + invViewProj[1] * clip.y +
           invViewProj[2] * clip.z + invViewProj[3] * clip.w;
}

float3 DivideHomogeneous(float4 world) {
    float fallbackW = world.w < 0.0 ? -1.0e-7 : 1.0e-7;
    return world.xyz / (abs(world.w) > 1.0e-7 ? world.w : fallbackW);
}


// Sub-voxel billows sampled in the material coordinates carried by the smoke.
float smokeHash(float3 p) {
    float3 q = frac(p * 0.1031);
    float3 r = q + dot(q, q.yzx + float3(33.33,33.33,33.33));
    return frac((r.x + r.y) * r.z);
}
float smokeNoise(float3 p) {
    float3 i = floor(p);
    float3 f = frac(p);
    float3 t = f * f * (float3(3.0,3.0,3.0) - 2.0 * f);
    float a = lerp(smokeHash(i), smokeHash(i + float3(1,0,0)), t.x);
    float b = lerp(smokeHash(i + float3(0,1,0)), smokeHash(i + float3(1,1,0)), t.x);
    float c = lerp(smokeHash(i + float3(0,0,1)), smokeHash(i + float3(1,0,1)), t.x);
    float d = lerp(smokeHash(i + float3(0,1,1)), smokeHash(i + float3(1,1,1)), t.x);
    return lerp(lerp(a,b,t.y), lerp(c,d,t.y), t.z);
}

float detailedSmokeDensity(float density, float detail) {
    // The transported density sets the outline of dilute wisps. Resolve the
    // sub-voxel relief progressively inside denser, self-shadowing folds.
    float erosion = 0.065 * (1.0 - detail) * (1.0 - detail);
    float brokenUp = max(0.0, density * (0.55 + 1.42 * detail) - erosion);
    float wisp = density * smoothstep(0.002, 0.022, density);
    return lerp(wisp, brokenUp, smoothstep(0.006, 0.043, density));
}

float smokeBillows(float3 position, float3 uvw) {
    float4 tracer = smokeMaterial.SampleLevel(smokeVolumeSampler, uvw, 0.0);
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

[numthreads(8, 8, 1)]
void main(uint3 dispatchId : SV_DispatchThreadID) {
    uint2 pixel = dispatchId.xy;
    uint2 dimensions = uint2(screenParams.xy);
    if (any(pixel >= dimensions)) return;
    float4 source = sceneColor.Load(int3(pixel, 0));
    float sceneZ = sceneDepth.Load(int3(pixel, 0));
    float2 uv = (float2(pixel) + 0.5) * screenParams.zw;
    float2 ndc = float2(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0);
    float4 nearH = UnprojectH(ndc, 0.0);
    float4 farH = UnprojectH(ndc, 1.0);
    float3 nearPoint = abs(nearH.w) > 1.0e-7 ? DivideHomogeneous(nearH) : cameraPos.xyz;
    float3 ray = normalize(abs(farH.w) > 1.0e-7
        ? DivideHomogeneous(farH) - nearPoint : farH.xyz);
    float3 origin = nearPoint;
    float sceneDistance = 3.402823e38;
    if (sceneZ < 0.999999) {
        float4 sceneH = UnprojectH(ndc, sceneZ);
        if (abs(sceneH.w) > 1.0e-7) sceneDistance = max(0.0, dot(DivideHomogeneous(sceneH) - origin, ray));
    }

    float3 lightDirection = normalize(float3(0.35, 0.8, -0.45));
    if (volumeAppearance.w > 0.5) {
        float3 haze = float3(0.41, 0.47, 0.54);
        float3 studio = lerp(haze, float3(0.14, 0.20, 0.29), smoothstep(-0.01, 0.46, ray.y));
        if (ray.y < -0.001 && origin.y > 0.0) {
            float distanceToFloor = -origin.y / ray.y;
            float2 ground = origin.xz + ray.xz * distanceToFloor;
            float2 lines = abs(frac(ground * 2.0 + float2(0.5, 0.5)) - float2(0.5, 0.5));
            float width = clamp(0.0035 * distanceToFloor, 0.008, 0.09);
            float grid = (1.0 - smoothstep(0.0, width, min(lines.x, lines.y))) * exp(-0.10 * distanceToFloor);
            float3 floorColor = float3(0.32, 0.39, 0.47) - float3(0.042, 0.042, 0.042) * grid;
            if (volumeOriginEnabled.w < 0.5) {
                // Basin accent lighting would draw a circular patch under a new plume.
                floorColor += float3(0.10, 0.10, 0.09) * exp(-0.13 * dot(ground, ground));
                float coverage = 1.0 - smoothstep(0.98, 1.01, max(abs(ground.x), abs(ground.y)));
                floorColor = lerp(floorColor, basinTiles(ground, 0.006), coverage);
            }
            if (volumeOriginEnabled.w > 0.5) {
                float3 floorPoint = float3(ground.x, 0.0, ground.y);
                float3 entry = (volumeOriginEnabled.xyz - floorPoint) / lightDirection;
                float3 exitT = (volumeOriginEnabled.xyz + volumeExtent.xyz - floorPoint) / lightDirection;
                float3 lo = min(entry, exitT);
                float3 hi = max(entry, exitT);
                float start = max(0.0, max(lo.x, max(lo.y, lo.z)));
                float lengthInVolume = min(hi.x, min(hi.y, hi.z)) - start;
                if (lengthInVolume > 0.0) {
                    float spacing = lengthInVolume / 32.0;
                    float tau = 0.0;
                    for (uint k = 0u; k < 32u; ++k) {
                        float3 probe = floorPoint + lightDirection * (start + (float(k) + 0.5) * spacing);
                        float3 shadowUVW = (probe - volumeOriginEnabled.xyz) / volumeExtent.xyz;
                        tau += max(0.0, smokeVolume.SampleLevel(smokeVolumeSampler, shadowUVW, 0.0).x) * spacing;
                    }
                    floorColor *= 0.54 + 0.46 * exp(-tau * volumeAppearance.x);
                }
            }
            studio = lerp(floorColor, haze, smoothstep(8.0, 35.0, distanceToFloor));
            sceneDistance = min(sceneDistance, distanceToFloor);
        }
        source = float4(studio * 4.5, 1.0);
    }

    if (volumeOriginEnabled.w > 0.5f) {
        float3 boxMin = volumeOriginEnabled.xyz;
        float3 boxMax = boxMin + volumeExtent.xyz;
        float3 safeRay = float3(abs(ray.x) < 1.0e-7 ? (ray.x < 0.0 ? -1.0e-7 : 1.0e-7) : ray.x,
                               abs(ray.y) < 1.0e-7 ? (ray.y < 0.0 ? -1.0e-7 : 1.0e-7) : ray.y,
                               abs(ray.z) < 1.0e-7 ? (ray.z < 0.0 ? -1.0e-7 : 1.0e-7) : ray.z);
        float3 invRay = 1.0f / safeRay;
        float3 t0 = (boxMin - origin) * invRay;
        float3 t1 = (boxMax - origin) * invRay;
        float3 nearBox = min(t0, t1);
        float3 farBox = max(t0, t1);
        float beginDistance = max(0.0f, max(nearBox.x, max(nearBox.y, nearBox.z)));
        float endDistance = min(sceneDistance, min(farBox.x, min(farBox.y, farBox.z)));
        if (endDistance <= beginDistance) {
            outputColor[pixel] = source;
            return;
        }
        uint steps = (uint)clamp(volumeAppearance.z, 16.0f, 192.0f);
        float stepLength = (endDistance - beginDistance) / (float)steps;
        float extinctionScale = volumeAppearance.x;
        float emissionScale = volumeAppearance.y;

        float transmittance = 1.0f;
        float3 radiance = 0.0f;
        float sampleOffset = 0.44 + 0.12 * frac(52.9829189 * frac(dot(float2(pixel), float2(0.06711056, 0.00583715))));
        for (uint step = 0; step < steps; ++step) {
            float distance = beginDistance + ((float)step + sampleOffset) * stepLength;
            float3 worldPosition = origin + ray * distance;
            float3 uvw = saturate((worldPosition - boxMin) / volumeExtent.xyz);
            float2 sampleValue = smokeVolume.SampleLevel(smokeVolumeSampler, uvw, 0.0f);
            float density = max(0.0f, sampleValue.x);
            if (density <= 1.0e-5f) continue;
            float detail = 1.0;
            if (volumeExtent.w > 0.5) {
                detail = smokeBillows(worldPosition, uvw);
                density = detailedSmokeDensity(density, detail);
            }
            float temperature = (sampleValue.y / sampleValue.x) * 65504.0;
            float heat = smoothstep(495.0, 1450.0, (temperature - 293.15) * (0.87 + 0.13 * detail) + 293.15);
            float sigma = density * extinctionScale * (1.0 - 0.36 * heat);
            float opacity = 1.0f - exp(-sigma * stepLength);
            // Cover the whole path to the edge of the simulated volume. Cluster
            // samples near the shaded point to retain surface self-shadowing.
            float3 lightExit = max((boxMin - worldPosition) / lightDirection, (boxMax - worldPosition) / lightDirection);
            float lightRange = max(0.0, min(lightExit.x, min(lightExit.y, lightExit.z)));
            float shadowDepth = 0.0f;
            for (uint shadowStep = 0; shadowStep < 12; ++shadowStep) {
                float interval = float(shadowStep) / 12.0;
                float nextInterval = interval + 1.0 / 12.0;
                float shadowStepLength = (nextInterval * nextInterval - interval * interval) * lightRange;
                float shadowDistance = interval * interval * lightRange + 0.5 * shadowStepLength;
                float3 lightUvw = uvw + lightDirection * (shadowDistance / volumeExtent.xyz);
                if (any(lightUvw < 0.0f) || any(lightUvw > 1.0f)) continue;
                float lightDensity = smokeVolume.SampleLevel(smokeVolumeSampler, lightUvw, 0.0f).x;
                if (volumeExtent.w > 0.5 && shadowStep < 2u) {
                    float localDetail = smokeBillows(worldPosition + lightDirection * shadowDistance, lightUvw);
                    lightDensity = detailedSmokeDensity(lightDensity, localDetail);
                }
                shadowDepth += max(0.0f, lightDensity) * extinctionScale * shadowStepLength;
            }
            float shadow = 0.14 + 0.68 * exp(-0.86 * shadowDepth) + 0.18 * exp(-0.16 * shadowDepth);
            float phase = 0.28f + 0.72f * max(dot(-ray, lightDirection), 0.0f);

            float3 smokeColor = lerp(float3(0.61f, 0.63f, 0.65f), float3(0.72f, 0.33f, 0.105f), heat * 0.42f);
            float edgeLighting = 1.0;
            if (volumeExtent.w > 0.5) {
                float3 probeUVW = uvw + lightDirection * (0.095 / volumeExtent.xyz);
                float probeDensity = smokeVolume.SampleLevel(smokeVolumeSampler, probeUVW, 0.0).x;
                float densityFacing = (sampleValue.x - probeDensity) / (0.035 + sampleValue.x + probeDensity);
                float towardLight = smokeBillows(worldPosition + lightDirection * 0.095, probeUVW);
                float detailWeight = smoothstep(0.007, 0.045, sampleValue.x);
                edgeLighting += clamp(1.25 * densityFacing + 1.4 * detailWeight * (detail - towardLight), -0.40, 0.48);
            }
            float lighting = 0.27 + (1.65 + 1.95 * volumeAppearance.w) * phase * shadow * edgeLighting;
            float sootAlbedo = volumeExtent.w > 0.5 ? lerp(0.90, 0.66, smoothstep(0.02, 0.16, sampleValue.x) * (1.0 - heat)) : 1.0;
            float3 smoke = smokeColor * sootAlbedo * lighting * lerp(1.0, 2.25, volumeAppearance.w);
            float3 flame = float3(1.0f, 0.11f + 0.35f * heat, 0.018f) *
                           (pow(heat, 2.7) * emissionScale * 3.0);
            radiance += transmittance * ((smoke + flame) * opacity);
            transmittance *= 1.0f - opacity;
            if (transmittance < 0.015f) break;
        }
        outputColor[pixel] = float4(source.rgb * transmittance + radiance, source.a);
        return;
    }

    if (depthParams.w > 0.5) {
        float opticalDepth = 0.0;
        uint tilesX = (dimensions.x + 15) / 16;
        uint tileIndex = (pixel.y / 16) * tilesX + pixel.x / 16;
        uint2 tileRange = tileRanges.Load2(tileIndex * 8u);
        for (uint j = 0; j < tileRange.y; ++j) {
            uint i = tileParticleIndices.Load((tileRange.x + j) * 4u);
            float4 particle = asfloat(particles.Load4(i * 16u));
            float extinction = asfloat(extinctionPerMeter.Load(i * 4u));
            if (extinction <= 0.0) continue;
            float radius = particle.w > 0.0 ? particle.w : fluidParams1.x;
            float3 toCenter = origin - particle.xyz;
            float along = dot(toCenter, ray);
            float discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
            if (discriminant < 0.0) continue;
            float root = sqrt(discriminant);
            float beginDistance = max(0.0, -along - root);
            float endDistance = min(-along + root, sceneDistance);
            if (endDistance > beginDistance)
                opticalDepth += (endDistance - beginDistance) * extinction;
        }
        if (opticalDepth <= 0.0) {
            outputColor[pixel] = source;
            return;
        }
        float transmittance = exp(-opticalDepth);
        float3 lightDirection = normalize(float3(fluidParams2.zw, fluidParams3.x));
        float phase = 0.25 + 0.75 * max(dot(-ray, lightDirection), 0.0);
        float3 singleScatter = fluidParams3.yzw * (0.25 * phase * (1.0 - transmittance));
        outputColor[pixel] = float4(source.rgb * transmittance + singleScatter, source.a);
        return;
    }

    float nearest = 3.402823e38;
    float smoothDepth = 0.0;
    float smoothThickness = 0.0;
    float totalWeight = 0.0;
    float3 smoothNormal = 0.0;
    uint tilesX = (dimensions.x + 15) / 16;
    uint tileIndex = (pixel.y / 16) * tilesX + pixel.x / 16;
    uint2 tileRange = tileRanges.Load2(tileIndex * 8u);
    for (uint j = 0; j < tileRange.y; ++j) {
        uint i = tileParticleIndices.Load((tileRange.x + j) * 4u);
        float4 particle = asfloat(particles.Load4(i * 16u));
        float radius = particle.w > 0.0 ? particle.w : fluidParams1.x;
        float3 toCenter = origin - particle.xyz;
        float along = dot(toCenter, ray);
        float discriminant = along * along - (dot(toCenter, toCenter) - radius * radius);
        if (discriminant < 0.0) continue;
        float root = sqrt(discriminant);
        float hit = -along - root;
        float exitHit = -along + root;
        if (hit <= 0.0) hit = exitHit;
        if (hit <= 0.0 || hit >= sceneDistance) continue;
        float3 normal = normalize(origin + ray * hit - particle.xyz);
        float thickness = max(0.0, min(exitHit, sceneDistance) - hit);
        float blendRange = max(0.01, radius * 0.35);
        if (hit < nearest) {
            float retained = totalWeight > 0.0 ? exp(-(nearest - hit) / blendRange) : 0.0;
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
            float weight = exp(-(hit - nearest) / blendRange);
            smoothDepth += hit * weight;
            smoothThickness += thickness * weight;
            smoothNormal += normal * weight;
            totalWeight += weight;
        }
    }
    if (totalWeight <= 0.0) {
        outputColor[pixel] = source;
        return;
    }

    float hitDistance = smoothDepth / totalWeight;
    float3 normal = normalize(smoothNormal / totalWeight);
    float thickness = smoothThickness / totalWeight;
    float f0 = pow((fluidParams1.w - 1.0) / (fluidParams1.w + 1.0), 2.0);
    float fresnel = f0 + (1.0 - f0) * pow(1.0 - saturate(dot(normal, -ray)), 5.0);
    float2 refractedUv = saturate(uv + normal.xy * 0.018);
    uint2 refractedPixel = min(uint2(refractedUv * screenParams.xy), dimensions - 1);
    float refractedDepth = sceneDepth.Load(int3(refractedPixel, 0));
    float3 refracted = source.rgb;
    float4 refractedH = UnprojectH(float2(refractedUv.x * 2.0 - 1.0, 1.0 - refractedUv.y * 2.0), refractedDepth);
    if (refractedDepth >= 0.999999 || abs(refractedH.w) <= 1.0e-7 ||
        dot(DivideHomogeneous(refractedH) - origin, ray) >= hitDistance)
        refracted = sceneColor.Load(int3(refractedPixel, 0)).rgb;
    float opacity = 1.0 - exp(-fluidParams1.z * max(thickness, 0.0));
    float3 lightDir = normalize(float3(0.35, 0.8, -0.45));
    float3 reflected = reflect(ray, normal);
    float3 environment = lerp(float3(0.12, 0.19, 0.23), float3(0.48, 0.68, 0.88), clamp(0.5 + 0.5 * reflected.y, 0.0, 1.0));
    float3 transmitted = refracted * float3(0.32, 0.68, 0.78) + float3(0.035, 0.18, 0.22) * (0.25 + 0.75 * max(dot(normal, lightDir), 0.0));
    float3 halfVector = normalize(lightDir - ray);
    float3 water = lerp(transmitted, environment, fresnel) + float3(0.9, 0.95, 1.0) * pow(max(dot(normal, halfVector), 0.0), 48.0) * fresnel;
    outputColor[pixel] = float4(lerp(source.rgb, water, opacity), source.a);
}
