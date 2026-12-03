// primal:strict-math

struct Particle {
    px: f32,
    py: f32,
    pz: f32,
    vx: f32,
    vy: f32,
    vz: f32,
    massKg: f32,
}

struct Params {
    metadata0: vec4<f32>,
    metadata1: vec4<f32>,
    metadata2: vec4<f32>,
    spherePosition: vec4<f32>,
    sphereVelocity: vec4<f32>,
    previousSpherePosition: vec4<f32>,
    contactImpulse: vec4<f32>,
    counts: vec4<u32>,
}

@group(0) @binding(0) var<storage, read> inputParticles: array<Particle>;
@group(0) @binding(1) var<storage, read_write> outputParticles: array<Particle>;
@group(0) @binding(2) var<storage, read> params: Params;
@group(0) @binding(3) var<storage, read_write> state: array<f32>;

const PI: f32 = 3.14159265359;

// counts.y is a runtime zero XOR mask. The bitcast round trip preserves the
// f32 bits and keeps each tested arithmetic boundary visible to WGSL lowering.
fn round32(value: f32) -> f32 {
    return bitcast<f32>(bitcast<u32>(value) ^ params.counts.y);
}

fn round3(value: vec3<f32>) -> vec3<f32> {
    return vec3<f32>(round32(value.x), round32(value.y), round32(value.z));
}

fn add32(left: f32, right: f32) -> f32 {
    return round32(left + right);
}

fn multiply32(left: f32, right: f32) -> f32 {
    return round32(left * right);
}

fn subtract32(left: f32, right: f32) -> f32 {
    return round32(left - right);
}

fn divide32(numerator: f32, denominator: f32) -> f32 {
    return round32(numerator / denominator);
}

fn scale3(value: vec3<f32>, factor: f32) -> vec3<f32> {
    return round3(value * factor);
}

// Correctly round sqrt for positive normal f32 inputs. The restoring loop
// consumes the 48-bit significand radicand as 24 two-bit groups. For integer
// root r and remainder rem, the midpoint square is r*r + r + 1/4, so rem > r
// rounds up; an exact midpoint tie cannot occur. Other inputs retain WGSL sqrt.
fn sqrtBinary32(value: f32) -> f32 {
    let bits = bitcast<u32>(value);
    let exponentField = (bits >> 23u) & 0xffu;
    if ((bits & 0x80000000u) != 0u || exponentField == 0u || exponentField == 0xffu) {
        return sqrt(value);
    }

    let mantissa = (bits & 0x007fffffu) | 0x00800000u;
    let exponent = i32(exponentField) - 127;
    let oddExponent = exponent & 1;
    let radicandShift = 23i + oddExponent;
    var remainder = 0u;
    var root = 0u;

    for (var pairIndex = 23i; pairIndex >= 0i; pairIndex -= 1i) {
        let sourceBit = pairIndex * 2i - radicandShift;
        var nextPair = 0u;
        if (sourceBit >= 0i) {
            nextPair = (mantissa >> u32(sourceBit)) & 3u;
        } else if (sourceBit == -1i) {
            nextPair = (mantissa & 1u) << 1u;
        }

        remainder = (remainder << 2u) | nextPair;
        root = root << 1u;
        let trial = (root << 1u) | 1u;
        if (remainder >= trial) {
            remainder -= trial;
            root += 1u;
        }
    }

    if (remainder > root) {
        root += 1u;
    }
    let resultExponent = (exponent - oddExponent) / 2i - 23i;
    return f32(root) * exp2(f32(resultExponent));
}

fn dotStable(left: vec3<f32>, right: vec3<f32>) -> f32 {
    let xProduct = multiply32(left.x, right.x);
    let yProduct = multiply32(left.y, right.y);
    let zProduct = multiply32(left.z, right.z);
    let xySum = add32(xProduct, yProduct);
    return add32(xySum, zProduct);
}

fn oneMinusExpNeg(value: f32) -> f32 {
    if (value >= 0.0 && value <= 0.125) {
        let sixthOrderTail = subtract32(1.0f / 120.0f,
            multiply32(value, 1.0f / 720.0f));
        let fifthOrderTerm = add32(-1.0f / 24.0f,
            multiply32(value, sixthOrderTail));
        let fourthOrderTerm = add32(1.0f / 6.0f,
            multiply32(value, fifthOrderTerm));
        let cubicTerm = add32(-0.5, multiply32(value, fourthOrderTerm));
        let resultFactor = add32(1.0, multiply32(value, cubicTerm));
        return multiply32(value, resultFactor);
    }
    return subtract32(1.0, exp(-value));
}

fn quantizeCouplingImpulse(value: f32) -> f32 {
    let scaledValue = multiply32(value, 65536.0);
    let positiveRounded = floor(add32(scaledValue, 0.5));
    let negativeRounded = -floor(add32(-scaledValue, 0.5));
    let roundedValue = select(negativeRounded, positiveRounded, scaledValue >= 0.0);
    return roundedValue * (1.0 / 65536.0);
}

fn quantizeCouplingDeltaVelocity(value: f32) -> f32 {
    let scaledValue = multiply32(value, 262144.0);
    let positiveRounded = floor(add32(scaledValue, 0.5));
    let negativeRounded = -floor(add32(-scaledValue, 0.5));
    let roundedValue = select(negativeRounded, positiveRounded, scaledValue >= 0.0);
    return roundedValue * (1.0 / 262144.0);
}

fn waterSurfaceSector(dx: f32, dz: f32) -> u32 {
    let tangent30 = 0.57735026919;
    let tangent60 = 1.73205080757;
    if (dz == 0.0) {
        return select(0u, 6u, dx < 0.0);
    }
    if (dx == 0.0) {
        return select(9u, 3u, dz > 0.0);
    }

    let absoluteX = abs(dx);
    let absoluteZ = abs(dz);
    if (dx > 0.0 && dz > 0.0) {
        if (absoluteZ < multiply32(absoluteX, tangent30)) { return 0u; }
        if (absoluteZ < multiply32(absoluteX, tangent60)) { return 1u; }
        return 2u;
    }
    if (dx < 0.0 && dz > 0.0) {
        if (absoluteX < multiply32(absoluteZ, tangent30)) { return 3u; }
        if (absoluteX < multiply32(absoluteZ, tangent60)) { return 4u; }
        return 5u;
    }
    if (dx < 0.0 && dz < 0.0) {
        if (absoluteZ < multiply32(absoluteX, tangent30)) { return 6u; }
        if (absoluteZ < multiply32(absoluteX, tangent60)) { return 7u; }
        return 8u;
    }
    if (absoluteX < multiply32(absoluteZ, tangent30)) { return 9u; }
    if (absoluteX < multiply32(absoluteZ, tangent60)) { return 10u; }
    return 11u;
}

fn couplingDistanceKey(distanceSquared: f32) -> u32 {
    let scaledDistance = multiply32(distanceSquared, 1048576.0);
    let baseKey = u32(scaledDistance);
    let fractionalDistance = subtract32(scaledDistance, f32(baseKey));
    return baseKey + select(0u, 1u, fractionalDistance >= 0.5);
}

@compute @workgroup_size(1, 1, 1)
fn main() {
    let particleCount = params.counts.x;
    let sphereCenter = params.spherePosition.xyz;
    let sphereVelocity = params.sphereVelocity.xyz;
    let sphereRadius = params.metadata2.y;
    let sphereMass = params.metadata2.z;
    let particleSpacing = params.metadata0.y;
    let particleRadius = params.metadata0.z;
    let initialWaterSurface = params.metadata0.x;
    let deltaTime = params.metadata1.x;
    let waterDensity = params.metadata1.y;
    let gravity = vec3<f32>(params.metadata1.z, params.metadata1.w, params.metadata2.x);

    // Estimate the local water surface in 12 angular sectors around the sphere.
    var sectorHeights: array<f32, 12>;
    for (var sectorIndex = 0u; sectorIndex < 12u; sectorIndex += 1u) {
        sectorHeights[sectorIndex] = -3.402823466e+38;
    }
    let surfaceInnerRadius = add32(sphereRadius, multiply32(0.5, particleSpacing));
    let surfaceOuterRadius = add32(multiply32(2.5, sphereRadius), particleSpacing);
    for (var particleIndex = 0u; particleIndex < particleCount; particleIndex += 1u) {
        let particle = inputParticles[particleIndex];
        let offsetX = subtract32(particle.px, sphereCenter.x);
        let offsetZ = subtract32(particle.pz, sphereCenter.z);
        let horizontalDistanceSquared = add32(
            multiply32(offsetX, offsetX), multiply32(offsetZ, offsetZ));
        if (horizontalDistanceSquared < surfaceInnerRadius * surfaceInnerRadius ||
            horizontalDistanceSquared > surfaceOuterRadius * surfaceOuterRadius ||
            particle.py > add32(initialWaterSurface, 0.20)) {
            continue;
        }
        let sector = waterSurfaceSector(offsetX, offsetZ);
        sectorHeights[sector] = max(sectorHeights[sector], particle.py);
    }

    var validSurfaceHeights: array<f32, 12>;
    var validSurfaceCount = 0u;
    for (var sectorIndex = 0u; sectorIndex < 12u; sectorIndex += 1u) {
        if (sectorHeights[sectorIndex] > -3.0e+38) {
            validSurfaceHeights[validSurfaceCount] =
                add32(sectorHeights[sectorIndex], particleRadius);
            validSurfaceCount += 1u;
        }
    }
    for (var itemIndex = 1u; itemIndex < validSurfaceCount; itemIndex += 1u) {
        let item = validSurfaceHeights[itemIndex];
        var insertionIndex = itemIndex;
        loop {
            if (insertionIndex == 0u || validSurfaceHeights[insertionIndex - 1u] <= item) {
                break;
            }
            validSurfaceHeights[insertionIndex] = validSurfaceHeights[insertionIndex - 1u];
            insertionIndex -= 1u;
        }
        validSurfaceHeights[insertionIndex] = item;
    }
    var waterSurface = params.metadata2.w;
    let hasWaterSurface = validSurfaceCount >= 4u;
    if (hasWaterSurface) {
        waterSurface = clamp(validSurfaceHeights[validSurfaceCount / 2u], particleRadius,
            add32(initialWaterSurface, 0.20));
    }

    // Estimate local water velocity with the same weighted neighborhood used by the CPU path.
    var waterVelocity = vec3<f32>(0.0);
    var velocityWeightSum = 0.0;
    let velocityReach = add32(sphereRadius, multiply32(2.0, particleSpacing));
    let velocityReachSquared = velocityReach * velocityReach;
    for (var particleIndex = 0u; particleIndex < particleCount; particleIndex += 1u) {
        let particle = inputParticles[particleIndex];
        let particleOffset = round3(vec3<f32>(particle.px, particle.py, particle.pz) - sphereCenter);
        let distanceSquared = dotStable(particleOffset, particleOffset);
        if (distanceSquared > velocityReachSquared) { continue; }

        let gaussianDenominator = multiply32(0.5, velocityReachSquared);
        let exponent = divide32(-distanceSquared, gaussianDenominator);
        let particleWeight = multiply32(particle.massKg, exp(exponent));
        let particleVelocity = vec3<f32>(particle.vx, particle.vy, particle.vz);
        waterVelocity = round3(waterVelocity + scale3(particleVelocity, particleWeight));
        velocityWeightSum = add32(velocityWeightSum, particleWeight);
    }
    if (velocityWeightSum > 1.0e-8) {
        waterVelocity = scale3(waterVelocity, divide32(1.0, velocityWeightSum));
    }

    // Compute submerged fraction, buoyancy, and drag impulse on the sphere.
    var submergedFraction = 0.0;
    if (hasWaterSurface) {
        let sphereBottom = subtract32(sphereCenter.y, sphereRadius);
        let submergedCap = clamp(subtract32(waterSurface, sphereBottom), 0.0, 2.0 * sphereRadius);
        let volumeTimesPi = multiply32(multiply32(multiply32(4.0f / 3.0f, PI), sphereRadius), sphereRadius);
        let sphereVolume = multiply32(volumeTimesPi, sphereRadius);
        let capTimesPi = multiply32(PI, submergedCap);
        let capAreaTimesHeight = multiply32(multiply32(capTimesPi, submergedCap),
            subtract32(sphereRadius, divide32(submergedCap, 3.0)));
        submergedFraction = divide32(capAreaTimesHeight, sphereVolume);
    }

    let volumeTimesPi = multiply32(multiply32(multiply32(4.0f / 3.0f, PI), sphereRadius), sphereRadius);
    let sphereVolume = multiply32(volumeTimesPi, sphereRadius);
    let gravityMagnitude = sqrtBinary32(dotStable(gravity, gravity));
    let buoyancyDensityVolume = multiply32(waterDensity, sphereVolume);
    let buoyancySubmergedVolume = multiply32(buoyancyDensityVolume, submergedFraction);
    let buoyancyGravity = multiply32(buoyancySubmergedVolume, gravityMagnitude);
    let upwardImpulse = select(0.0, multiply32(buoyancyGravity, deltaTime), hasWaterSurface);

    let dragPerStep = multiply32(params.metadata0.w, deltaTime);
    let dragArgument = multiply32(dragPerStep, submergedFraction);
    let drag = select(0.0, oneMinusExpNeg(dragArgument), hasWaterSurface);
    let relativeWaterVelocity = round3(waterVelocity - sphereVelocity);
    let dragScale = multiply32(sphereMass, drag);
    let dragImpulse = scale3(relativeWaterVelocity, dragScale);
    var sphereImpulse = round3(vec3<f32>(0.0, upwardImpulse, 0.0) + dragImpulse);
    sphereImpulse = vec3<f32>(
        quantizeCouplingImpulse(sphereImpulse.x),
        quantizeCouplingImpulse(sphereImpulse.y),
        quantizeCouplingImpulse(sphereImpulse.z));

    // Select up to 64 nearby water particles in deterministic distance-key/index order.
    let reactionReach = add32(sphereRadius, multiply32(2.5, particleSpacing));
    let reactionReachSquared = reactionReach * reactionReach;
    let reactionReachKey = couplingDistanceKey(reactionReachSquared);
    let reactionCenter = params.previousSpherePosition.xyz;
    let previousWaterSurface = params.metadata2.w;
    var bestDistanceKeys: array<u32, 64>;
    var bestParticleIndices: array<u32, 64>;
    for (var slot = 0u; slot < 64u; slot += 1u) {
        bestDistanceKeys[slot] = 0xffffffffu;
        bestParticleIndices[slot] = 0xffffffffu;
    }

    for (var particleIndex = 0u; particleIndex < particleCount; particleIndex += 1u) {
        let particle = inputParticles[particleIndex];
        let particleOffset = round3(vec3<f32>(particle.px, particle.py, particle.pz) - reactionCenter);
        let distanceSquared = dotStable(particleOffset, particleOffset);
        let distanceKey = couplingDistanceKey(distanceSquared);
        if (distanceKey > reactionReachKey ||
            particle.py > add32(previousWaterSurface, particleRadius)) {
            continue;
        }

        var insertionIndex = 64u;
        for (var slot = 0u; slot < 64u; slot += 1u) {
            let comesBefore = distanceKey < bestDistanceKeys[slot] ||
                (distanceKey == bestDistanceKeys[slot] && particleIndex < bestParticleIndices[slot]);
            if (comesBefore) {
                insertionIndex = slot;
                break;
            }
        }
        if (insertionIndex < 64u) {
            for (var slot = 63u; slot > insertionIndex; slot -= 1u) {
                bestDistanceKeys[slot] = bestDistanceKeys[slot - 1u];
                bestParticleIndices[slot] = bestParticleIndices[slot - 1u];
            }
            bestDistanceKeys[insertionIndex] = distanceKey;
            bestParticleIndices[insertionIndex] = particleIndex;
        }
    }

    var reactionWeights: array<f32, 64>;
    var reactionWeightSum = 0.0;
    var participantCount = 0u;
    for (var slot = 0u; slot < 64u; slot += 1u) {
        if (bestParticleIndices[slot] == 0xffffffffu) { break; }
        let quantizedDistanceSquared = f32(bestDistanceKeys[slot]) * (1.0 / 1048576.0);
        let distanceRatio = divide32(sqrtBinary32(quantizedDistanceSquared), reactionReach);
        let distanceWeight = max(0.02, subtract32(1.0, distanceRatio));
        let weight = multiply32(inputParticles[bestParticleIndices[slot]].massKg, distanceWeight);
        reactionWeights[slot] = weight;
        reactionWeightSum = add32(reactionWeightSum, weight);
        participantCount = slot + 1u;
    }
    if (participantCount == 0u || reactionWeightSum <= 1.0e-8) {
        sphereImpulse = vec3<f32>(0.0);
    }

    // Apply the opposite impulse to selected water particles and accumulate reaction.
    for (var particleIndex = 0u; particleIndex < particleCount; particleIndex += 1u) {
        outputParticles[particleIndex] = inputParticles[particleIndex];
    }
    var waterReaction = vec3<f32>(0.0);
    if (reactionWeightSum > 1.0e-8) {
        for (var slot = 0u; slot < participantCount; slot += 1u) {
            let particleIndex = bestParticleIndices[slot];
            let impulseScale = divide32(-reactionWeights[slot], reactionWeightSum);
            let particleImpulse = scale3(sphereImpulse, impulseScale);
            var particle = outputParticles[particleIndex];
            let inverseParticleMass = divide32(1.0, particle.massKg);
            var deltaVelocity = scale3(particleImpulse, inverseParticleMass);
            deltaVelocity = vec3<f32>(
                quantizeCouplingDeltaVelocity(deltaVelocity.x),
                quantizeCouplingDeltaVelocity(deltaVelocity.y),
                quantizeCouplingDeltaVelocity(deltaVelocity.z));
            particle.vx += deltaVelocity.x;
            particle.vy += deltaVelocity.y;
            particle.vz += deltaVelocity.z;
            outputParticles[particleIndex] = particle;
            waterReaction = round3(waterReaction + scale3(deltaVelocity, particle.massKg));
        }
    }

    // Integrate the sphere from contact and water reaction impulses, then publish state.
    let totalSphereImpulse = round3(params.contactImpulse.xyz - waterReaction);
    let inverseSphereMass = divide32(1.0, sphereMass);
    let sphereVelocityChange = scale3(totalSphereImpulse, inverseSphereMass);
    var nextSphereVelocity = round3(sphereVelocity + sphereVelocityChange);
    nextSphereVelocity = vec3<f32>(
        quantizeCouplingDeltaVelocity(nextSphereVelocity.x),
        quantizeCouplingDeltaVelocity(nextSphereVelocity.y),
        quantizeCouplingDeltaVelocity(nextSphereVelocity.z));
    let quantizedSphereVelocityChange = round3(nextSphereVelocity - sphereVelocity);
    let appliedSphereImpulse = scale3(quantizedSphereVelocityChange, sphereMass);

    state[0] = sphereCenter.x;
    state[1] = sphereCenter.y;
    state[2] = sphereCenter.z;
    state[3] = nextSphereVelocity.x;
    state[4] = nextSphereVelocity.y;
    state[5] = nextSphereVelocity.z;
    state[6] = appliedSphereImpulse.x * (1.0 / deltaTime);
    state[7] = appliedSphereImpulse.y * (1.0 / deltaTime);
    state[8] = appliedSphereImpulse.z * (1.0 / deltaTime);

    let totalWaterReaction = waterReaction - params.contactImpulse.xyz;
    state[9] = totalWaterReaction.x;
    state[10] = totalWaterReaction.y;
    state[11] = totalWaterReaction.z;
    state[12] = sphereRadius;
    state[13] = sphereMass;
    state[14] = sphereCenter.y - sphereRadius;
    state[15] = waterSurface;
    state[16] = submergedFraction;
    state[17] = 0.0;
    state[18] = 0.0;
    state[19] = 0.0;
}
