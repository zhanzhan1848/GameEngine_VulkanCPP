// primal:strict-math
struct Particle {
    px: f32, py: f32, pz: f32,
    vx: f32, vy: f32, vz: f32,
    massKg: f32,
}
struct Sphere { centerRadius: vec4<f32>, velocityDynamic: vec4<f32> }
struct ParameterBuffer {
    boundsMinimum: vec4<f32>,
    boundsMaximum: vec4<f32>,
    gravityAndRestDensity: vec4<f32>,
    fluid: vec4<f32>,
    counts: vec4<f32>,
    gridDimensions: vec4<u32>,
    dispatchControl: vec4<u32>,
}
struct ParticleInputBuffer { particles: array<Particle> }
struct ParticleOutputBuffer { particles: array<Particle> }
struct ObstacleBuffer { obstacles: array<Sphere> }
struct CellHeadBuffer { heads: array<atomic<u32>> }
struct NextBuffer { next: array<u32> }
struct PredictedBuffer { values: array<vec4<f32>> }
struct LambdaBuffer { values: array<f32> }

@group(0) @binding(0) var<storage, read> inputParticles: ParticleInputBuffer;
@group(0) @binding(1) var<uniform> params: ParameterBuffer;
@group(0) @binding(2) var<storage, read> obstacles: ObstacleBuffer;
@group(0) @binding(3) var<storage, read_write> cellHeads: CellHeadBuffer;
@group(0) @binding(4) var<storage, read_write> nextIndices: NextBuffer;
@group(0) @binding(5) var<storage, read_write> predictedA: PredictedBuffer;
@group(0) @binding(6) var<storage, read_write> predictedB: PredictedBuffer;
@group(0) @binding(7) var<storage, read_write> lambdas: LambdaBuffer;
@group(0) @binding(8) var<storage, read_write> outputParticles: ParticleOutputBuffer;

// dispatchControl.z is a runtime uniform zero. Keeping the XOR and bitcasts
// live makes each marked arithmetic boundary observable to WGSL lowering, so
// multiply/add pairs cannot be contracted across the binary32 round trip.
fn round32(value: f32) -> f32 { return bitcast<f32>(bitcast<u32>(value) ^ params.dispatchControl.z); }
fn round2(value: vec2<f32>) -> vec2<f32> {
    return vec2<f32>(round32(value.x), round32(value.y));
}
fn round3(value: vec3<f32>) -> vec3<f32> {
    return vec3<f32>(round32(value.x), round32(value.y), round32(value.z));
}
const INVALID_PARTICLE: u32 = 0xffffffffu;
const POSITION_GRID_METERS: f32 = 1.52587890625e-5;
const PI: f32 = 3.14159265358979323846;

fn square24(value: u32) -> vec2<u32> {
    // Return {high, low} for value*value. The 16-bit limbs keep every
    // intermediate product within u32, including the doubled cross term.
    let low16 = value & 0xffffu;
    let high16 = value >> 16u;
    let p00 = low16 * low16;
    let p01 = low16 * high16;
    let p11 = high16 * high16;
    let crossLow = (p01 & 0x7fffu) << 17u;
    let crossHigh = p01 >> 15u;
    let low = p00 + crossLow;
    let carry = select(0u, 1u, low < p00);
    let high = p11 + crossHigh + carry;
    return vec2<u32>(high, low);
}
fn subtract64(a: vec2<u32>, b: vec2<u32>) -> vec2<u32> {
    let low = a.y - b.y;
    let borrow = select(0u, 1u, a.y < b.y);
    return vec2<u32>(a.x - b.x - borrow, low);
}
fn packSqrtRoot(rootInput: u32, exponentInput: i32) -> f32 {
    var root = rootInput;
    var exponent = exponentInput;
    if (root == 0x01000000u) { root = 0x00800000u; exponent += 1; }
    let bits = (u32(exponent + 127) << 23u) | (root & 0x007fffffu);
    return bitcast<f32>(bits);
}
// Correctly round sqrt for positive normal f32 inputs. The restoring loop
// consumes the 48-bit significand radicand as 24 two-bit groups. For the final
// integer root r, the midpoint square is r*r + r + 1/4; because the remainder
// is integral, remainder > r rounds up, and an exact tie cannot occur.
// Preserve WGSL sqrt behavior for signed zero, negative values, subnormals,
// infinities, and NaNs.
fn sqrtRestoringBinary32(value: f32) -> f32 {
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
    for (var pair = 23i; pair >= 0i; pair -= 1i) {
        let sourceBit = pair * 2i - radicandShift;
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
    if (remainder > root) { root += 1u; }
    let resultExponent = (exponent - oddExponent) / 2i;
    return packSqrtRoot(root, resultExponent);
}
fn sqrtBinary32(value: f32) -> f32 {
    let bits = bitcast<u32>(value);
    let exponentField = (bits >> 23u) & 0xffu;
    if ((bits & 0x80000000u) != 0u || exponentField == 0u || exponentField == 0xffu) {
        return sqrt(value);
    }

    let mantissa = (bits & 0x007fffffu) | 0x00800000u;
    let exponent = i32(exponentField) - 127;
    let oddExponent = exponent & 1;
    let resultExponent = (exponent - oddExponent) / 2i;
    let radicandShift = 23u + u32(oddExponent);
    let radicand = vec2<u32>(mantissa >> (32u - radicandShift), mantissa << radicandShift);

    // Native sqrt supplies only an initial 24-bit root candidate. Correctness
    // comes from exact 48-bit integer comparisons, not native sqrt accuracy.
    let candidate = sqrt(value);
    let candidateBits = bitcast<u32>(candidate);
    let candidateExponent = i32((candidateBits >> 23u) & 0xffu);
    let expectedExponent = resultExponent + 127;
    var root: u32;
    if (candidateExponent == expectedExponent) {
        root = (candidateBits & 0x007fffffu) | 0x00800000u;
    } else if (candidateExponent == expectedExponent + 1 &&
               (candidateBits & 0x007fffffu) == 0u) {
        root = 0x01000000u;
    } else {
        return sqrtRestoringBinary32(value);
    }

    // With an integer radicand N, the midpoint between r and r + 1
    // squares to r² + r + 1/4. Both comparisons below are exact integers.
    for (var attempt = 0u; attempt < 3u; attempt += 1u) {
        let square = square24(root);
        let radicandAtLeastSquare = radicand.x > square.x ||
            (radicand.x == square.x && radicand.y >= square.y);
        if (radicandAtLeastSquare) {
            let delta = subtract64(radicand, square);
            if (delta.x == 0u && delta.y <= root) {
                return packSqrtRoot(root, resultExponent);
            }
            root += 1u;
        } else {
            let delta = subtract64(square, radicand);
            if (delta.x == 0u && delta.y < root) {
                return packSqrtRoot(root, resultExponent);
            }
            root -= 1u;
        }
    }
    return sqrtRestoringBinary32(value);
}
fn dotStable(a: vec3<f32>, b: vec3<f32>) -> f32 {
    let x = round32(a.x * b.x);
    let y = round32(a.y * b.y);
    let z = round32(a.z * b.z);
    let xy = round32(x + y);
    return round32(xy + z);
}
fn lengthStable(value: vec3<f32>) -> f32 {
    return sqrtBinary32(dotStable(value, value));
}
fn lengthStable2(value: vec2<f32>) -> f32 {
    let x = round32(value.x * value.x);
    let z = round32(value.y * value.y);
    let sum = round32(x + z);
    return sqrtBinary32(sum);
}

fn stateAt(index: u32, bufferIndex: u32) -> vec4<f32> {
    if (bufferIndex == 0u) { return predictedA.values[index]; }
    return predictedB.values[index];
}
fn storeState(index: u32, bufferIndex: u32, value: vec4<f32>) {
    if (bufferIndex == 0u) { predictedA.values[index] = value; }
    else { predictedB.values[index] = value; }
}
fn poly6(distanceSquared: f32, radius: f32) -> f32 {
    let radiusSquared = round32(radius * radius);
    if (distanceSquared >= radiusSquared) { return 0.0; }
    let term = round32(radiusSquared - distanceSquared);
    let coefficientTimesTerm = round32(params.boundsMinimum.w * term);
    let coefficientTimesTermSquared = round32(coefficientTimesTerm * term);
    return round32(coefficientTimesTermSquared * term);
}
fn spikyGradient(difference: vec3<f32>, distance: f32, radius: f32) -> vec3<f32> {
    if (distance <= 1.0e-6 || distance >= radius) { return vec3<f32>(0.0); }
    let delta = round32(radius - distance);
    let coefficientTimesDelta = round32(params.boundsMaximum.w * delta);
    let weighted = round32(coefficientTimesDelta * delta);
    let scale = round32(weighted / distance);
    return round3(difference * scale);
}
fn safeNormal(value: vec3<f32>, magnitude: f32) -> vec3<f32> {
    if (magnitude > 1.0e-8) { return round3(value * round32(1.0 / magnitude)); }
    return vec3<f32>(0.0, 1.0, 0.0);
}
fn quantizePosition(value: vec3<f32>) -> vec3<f32> {
    let magnitudeInGridUnits = round3(abs(value) / POSITION_GRID_METERS);
    let roundedGridUnits = round3(magnitudeInGridUnits + vec3<f32>(0.5));
    let signedGridUnits = round3(sign(value) * floor(roundedGridUnits));
    return signedGridUnits * POSITION_GRID_METERS;
}
fn particleCell(position: vec3<f32>) -> vec3<i32> {
    let local = clamp(round3(round3(position - params.boundsMinimum.xyz) / params.fluid.x),
                      vec3<f32>(0.0), vec3<f32>(params.gridDimensions.xyz) - vec3<f32>(1.0));
    return vec3<i32>(floor(local));
}
fn flattenCell(cell: vec3<i32>) -> u32 {
    return (u32(cell.y) * params.gridDimensions.z + u32(cell.z)) * params.gridDimensions.x + u32(cell.x);
}
fn sortCell(cell: u32, particleCount: u32) {
    var current = atomicLoad(&cellHeads.heads[cell]);
    var sortedHead = INVALID_PARTICLE;
    var guardCount = 0u;
    loop {
        if (current == INVALID_PARTICLE || guardCount >= particleCount) { break; }
        guardCount += 1u;
        let next = nextIndices.next[current];
        if (sortedHead == INVALID_PARTICLE || current < sortedHead) {
            nextIndices.next[current] = sortedHead;
            sortedHead = current;
        } else {
            var previous = sortedHead;
            var following = nextIndices.next[previous];
            loop {
                if (following == INVALID_PARTICLE || following >= current) { break; }
                previous = following;
                following = nextIndices.next[previous];
            }
            nextIndices.next[current] = following;
            nextIndices.next[previous] = current;
        }
        current = next;
    }
    atomicStore(&cellHeads.heads[cell], sortedHead);
}
fn neighborCursors(position: vec3<f32>) -> array<u32, 27> {
    var cursors: array<u32, 27>;
    let center = particleCell(position);
    var slot = 0u;
    for (var oy = -1; oy <= 1; oy += 1) {
        for (var oz = -1; oz <= 1; oz += 1) {
            for (var ox = -1; ox <= 1; ox += 1) {
                let cell = center + vec3<i32>(ox, oy, oz);
                if (any(cell < vec3<i32>(0)) || any(cell >= vec3<i32>(params.gridDimensions.xyz))) {
                    cursors[slot] = INVALID_PARTICLE;
                } else {
                    cursors[slot] = atomicLoad(&cellHeads.heads[flattenCell(cell)]);
                }
                slot += 1u;
            }
        }
    }
    return cursors;
}
fn nextNeighbor(cursors: ptr<function, array<u32, 27>>) -> u32 {
    var smallest = INVALID_PARTICLE;
    var selected = 27u;
    for (var slot = 0u; slot < 27u; slot += 1u) {
        if ((*cursors)[slot] < smallest) {
            smallest = (*cursors)[slot];
            selected = slot;
        }
    }
    if (selected < 27u) {
        (*cursors)[selected] = nextIndices.next[smallest];
    }
    return smallest;
}
fn positionFeasible(position: vec3<f32>, radius: f32, obstacleCount: u32) -> bool {
    for (var axis = 0u; axis < 3u; axis += 1u) {
        if (position[axis] < params.boundsMinimum[axis] + radius - 1.0e-5 ||
            position[axis] > params.boundsMaximum[axis] - radius + 1.0e-5) { return false; }
    }
    for (var j = 0u; j < obstacleCount; j += 1u) {
        let sphere = obstacles.obstacles[j].centerRadius;
        if (lengthStable(position - sphere.xyz) < sphere.w + radius - 1.0e-5) { return false; }
    }
    return true;
}
fn projectPositionConstraints(positionInput: vec3<f32>, radius: f32, obstacleCount: u32) -> vec4<f32> {
    var position = positionInput;
    for (var iteration = 0u; iteration < 64u; iteration += 1u) {
        let before = position;
        position = clamp(position, params.boundsMinimum.xyz + vec3<f32>(radius),
                         params.boundsMaximum.xyz - vec3<f32>(radius));
        for (var j = 0u; j < obstacleCount; j += 1u) {
            let sphere = obstacles.obstacles[j].centerRadius;
            let offset = round3(position - sphere.xyz);
            let distance = lengthStable(offset);
            let minimumDistance = round32(sphere.w + radius);
            if (distance < minimumDistance) {
                let projectedOffset = round3(safeNormal(offset, distance) * minimumDistance);
                position = round3(sphere.xyz + projectedOffset);
            }
        }
        let floorY = params.boundsMinimum.y + radius;
        if (position.y <= floorY + 1.0e-4) {
            position.y = max(position.y, floorY);
            for (var j = 0u; j < obstacleCount; j += 1u) {
                let sphere = obstacles.obstacles[j].centerRadius;
                let separation = round32(sphere.w + radius);
                let centerToFloor = round32(floorY - sphere.y);
                if (centerToFloor >= 0.0 || centerToFloor <= -separation) { continue; }
                let separationSquared = round32(separation * separation);
                let heightSquared = round32(centerToFloor * centerToFloor);
                let minimumHorizontal = sqrtBinary32(max(0.0, round32(separationSquared - heightSquared)));
                let horizontalOffset = round2(position.xz - sphere.xz);
                let horizontal = lengthStable2(horizontalOffset);
                if (horizontal >= minimumHorizontal) { continue; }
                var direction = vec2<f32>(1.0, 0.0);
                if (horizontal > 1.0e-8) {
                    direction = round2(horizontalOffset * round32(1.0 / horizontal));
                }
                let projectedOffset = round2(direction * minimumHorizontal);
                let projectedHorizontal = round2(sphere.xz + projectedOffset);
                position.x = projectedHorizontal.x;
                position.z = projectedHorizontal.y;
            }
        }
        if (any(position != position) || any(abs(position) > vec3<f32>(3.402823e38))) {
            return vec4<f32>(position, 0.0);
        }
        if (positionFeasible(position, radius, obstacleCount)) { return vec4<f32>(position, 1.0); }
        let motion = position - before;
        if (dotStable(motion, motion) <= 1.0e-14) { break; }
    }
    if (positionFeasible(position, radius, obstacleCount)) { return vec4<f32>(position, 1.0); }
    return vec4<f32>(position, 0.0);
}

@compute @workgroup_size(64, 1, 1)
fn main(@builtin(global_invocation_id) invocation: vec3<u32>) {
    let i = invocation.x;
    let particleCount = u32(params.counts.x);
    let mode = params.dispatchControl.x;
    let predictedIndex = params.dispatchControl.y;
    if (mode == 0u) {
        if (i < params.gridDimensions.w) { atomicStore(&cellHeads.heads[i], INVALID_PARTICLE); }
        return;
    }
    if (mode == 1u) {
        if (i >= particleCount) { return; }
        let particle = inputParticles.particles[i];
        let velocity = vec3<f32>(particle.vx, particle.vy, particle.vz);
        let dtSquared = round32(params.fluid.z * params.fluid.z);
        let velocityStep = round3(velocity * params.fluid.z);
        let gravityStep = round3(params.gravityAndRestDensity.xyz * dtSquared);
        let positionStep = round3(vec3<f32>(particle.px, particle.py, particle.pz) + velocityStep);
        let position = round3(positionStep + gravityStep);
        predictedA.values[i] = vec4<f32>(position, particle.massKg);
        let cell = particleCell(position);
        nextIndices.next[i] = atomicExchange(&cellHeads.heads[flattenCell(cell)], i);
        return;
    }
    if (mode == 2u) {
        if (i >= particleCount) { return; }
        let position = stateAt(i, predictedIndex).xyz;
        let cell = particleCell(position);
        nextIndices.next[i] = atomicExchange(&cellHeads.heads[flattenCell(cell)], i);
        return;
    }
    if (mode == 6u) {
        if (i < params.gridDimensions.w) { sortCell(i, particleCount); }
        return;
    }
    if (mode == 3u) {
        if (i >= particleCount) { return; }
        let state = stateAt(i, predictedIndex);
        let position = state.xyz;
        let h = params.fluid.x;
        let restDensity = params.gravityAndRestDensity.w;
        var density = round32(state.w * poly6(0.0, h));
        var gradientSum = vec3<f32>(0.0);
        var gradientSquares = 0.0;
        var cursors = neighborCursors(position);
        var guardCount = 0u;
        loop {
            if (guardCount >= particleCount) { break; }
            let j = nextNeighbor(&cursors);
            if (j == INVALID_PARTICLE) { break; }
            guardCount += 1u;
            if (j != i) {
                let other = stateAt(j, predictedIndex);
                let difference = round3(position - other.xyz);
                let distanceSquared = dotStable(difference, difference);
                if (distanceSquared < round32(h * h)) {
                    let distance = round32(sqrtBinary32(distanceSquared));
                    density = round32(density + round32(other.w * poly6(distanceSquared, h)));
                    let gradientScale = round32(other.w / restDensity);
                    let gradient = round3(spikyGradient(difference, distance, h) * gradientScale);
                    gradientSum = round3(gradientSum + gradient);
                    gradientSquares = round32(gradientSquares + dotStable(gradient, gradient));
                }
            }
        }
        let normalizedDensity = round32(density / restDensity);
        let constraint = round32(normalizedDensity - 1.02);
        let gradientSumSquares = dotStable(gradientSum, gradientSum);
        let gradientDenominator = round32(gradientSquares + gradientSumSquares);
        let denominator = round32(gradientDenominator + 1.0e-6);
        lambdas.values[i] = round32(-max(0.0, constraint) / denominator);
        return;
    }
    if (mode == 4u) {
        if (i >= particleCount) { return; }
        let state = stateAt(i, predictedIndex);
        let position = state.xyz;
        let h = params.fluid.x;
        let restDensity = params.gravityAndRestDensity.w;
        let referenceOffset = round32(0.3 * h);
        let referenceDistanceSquared = round32(referenceOffset * referenceOffset);
        let reference = max(poly6(referenceDistanceSquared, h), 1.0e-6);
        var delta = vec3<f32>(0.0);
        var cursors = neighborCursors(position);
        var guardCount = 0u;
        loop {
            if (guardCount >= particleCount) { break; }
            let j = nextNeighbor(&cursors);
            if (j == INVALID_PARTICLE) { break; }
            guardCount += 1u;
            if (j != i) {
                let other = stateAt(j, predictedIndex);
                let difference = round3(position - other.xyz);
                let distanceSquared = dotStable(difference, difference);
                if (distanceSquared < round32(h * h)) {
                    let distance = round32(sqrtBinary32(distanceSquared));
                    let ratio = round32(poly6(round32(distance * distance), h) / reference);
                    let ratioSquared = round32(ratio * ratio);
                    let ratioFourth = round32(ratioSquared * ratioSquared);
                    let artificialPressure = round32(-0.00001 * ratioFourth);
                    let pressurePair = round32(lambdas.values[i] + lambdas.values[j]);
                    let pressure = round32(pressurePair + artificialPressure);
                    let weightedPressure = round32(other.w * pressure);
                    let correctionScale = round32(weightedPressure / restDensity);
                    delta = round3(delta + round3(spikyGradient(difference, distance, h) * correctionScale));
                }
            }
        }
        let obstacleCount = u32(params.counts.z);
        let first = projectPositionConstraints(round3(position + delta), params.fluid.y, obstacleCount);
        let corrected = quantizePosition(first.xyz);
        let second = projectPositionConstraints(corrected, params.fluid.y, obstacleCount);
        var outputPosition = second.xyz;
        if (min(first.w, second.w) < 0.5) {
            // Keep the quiet NaN runtime-valued: Tint cannot intern a constant NaN.
            let invalidBits = 0x7fc00000u | (i & 0x003fffffu);
            outputPosition = vec3<f32>(bitcast<f32>(invalidBits));
        }
        storeState(i, 1u - predictedIndex, vec4<f32>(outputPosition, state.w));
        return;
    }
    if (mode == 5u) {
        if (i >= particleCount) { return; }
        let original = inputParticles.particles[i];
        let previous = vec3<f32>(original.px, original.py, original.pz);
        let position = stateAt(i, predictedIndex).xyz;
        let displacement = round3(position - previous);
        let inverseStep = round32(1.0 / params.fluid.z);
        var velocity = round3(displacement * inverseStep);
        let radius = params.fluid.y;
        let damping = params.fluid.w;
        let obstacleCount = u32(params.counts.z);
        for (var j = 0u; j < obstacleCount; j += 1u) {
            let obstacle = obstacles.obstacles[j];
            let sphere = obstacle.centerRadius;
            let difference = position - sphere.xyz;
            let distance = lengthStable(difference);
            let normal = safeNormal(difference, distance);
            let normalSpeed = dotStable(velocity, normal);
            if (distance <= sphere.w + radius + 1.0e-5) {
                if (obstacle.velocityDynamic.w > 0.5) {
                    let relativeVelocity = vec3<f32>(original.vx, original.vy, original.vz) -
                        obstacle.velocityDynamic.xyz;
                    let incoming = dotStable(relativeVelocity, normal);
                    if (incoming < 0.0) {
                        let impulseProduct = round32(original.massKg * (1.0 + damping));
                        let impulseMagnitude = round32(-impulseProduct * incoming);
                        let impulse = round3(normal * impulseMagnitude);
                        let inverseMass = round32(1.0 / original.massKg);
                        velocity = round3(velocity + round3(impulse * inverseMass));
                    }
                } else if (normalSpeed < 0.0) {
                    let bounceMagnitude = round32((1.0 + damping) * normalSpeed);
                    velocity = round3(velocity - round3(normal * bounceMagnitude));
                }
            }
        }
        for (var axis = 0u; axis < 3u; axis += 1u) {
            if ((position[axis] <= params.boundsMinimum[axis] + radius + 1.0e-5 && velocity[axis] < 0.0) ||
                (position[axis] >= params.boundsMaximum[axis] - radius - 1.0e-5 && velocity[axis] > 0.0)) {
                velocity[axis] = round32(velocity[axis] * -damping);
            }
        }
        outputParticles.particles[i] = Particle(position.x, position.y, position.z,
            velocity.x, velocity.y, velocity.z, original.massKg);
    }
}
