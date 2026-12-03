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

const INVALID_PARTICLE: u32 = 0xffffffffu;
const POSITION_GRID_METERS: f32 = 1.52587890625e-5;
const PI: f32 = 3.14159265358979323846;

fn dotStable(a: vec3<f32>, b: vec3<f32>) -> f32 {
    let x = a.x * b.x;
    let y = a.y * b.y;
    let z = a.z * b.z;
    let xy = x + y;
    return xy + z;
}
fn lengthStable(value: vec3<f32>) -> f32 {
    return sqrt(dotStable(value, value));
}
fn lengthStable2(value: vec2<f32>) -> f32 {
    let x = value.x * value.x;
    let z = value.y * value.y;
    let sum = x + z;
    return sqrt(sum);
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
    let radiusSquared = radius * radius;
    if (distanceSquared >= radiusSquared) { return 0.0; }
    let term = radiusSquared - distanceSquared;
    return params.boundsMinimum.w * term * term * term;
}
fn spikyGradient(difference: vec3<f32>, distance: f32, radius: f32) -> vec3<f32> {
    if (distance <= 1.0e-6 || distance >= radius) { return vec3<f32>(0.0); }
    let delta = radius - distance;
    let scale = params.boundsMaximum.w * delta * delta / distance;
    return difference * scale;
}
fn safeNormal(value: vec3<f32>, magnitude: f32) -> vec3<f32> {
    if (magnitude > 1.0e-8) { return value * (1.0 / magnitude); }
    return vec3<f32>(0.0, 1.0, 0.0);
}
fn quantizePosition(value: vec3<f32>) -> vec3<f32> {
    return sign(value) * floor(abs(value) / POSITION_GRID_METERS + vec3<f32>(0.5)) * POSITION_GRID_METERS;
}
fn particleCell(position: vec3<f32>) -> vec3<i32> {
    let local = clamp((position - params.boundsMinimum.xyz) / params.fluid.x,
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
            let offset = position - sphere.xyz;
            let distance = lengthStable(offset);
            let minimumDistance = sphere.w + radius;
            if (distance < minimumDistance) { position = sphere.xyz + safeNormal(offset, distance) * minimumDistance; }
        }
        let floorY = params.boundsMinimum.y + radius;
        if (position.y <= floorY + 1.0e-4) {
            position.y = max(position.y, floorY);
            for (var j = 0u; j < obstacleCount; j += 1u) {
                let sphere = obstacles.obstacles[j].centerRadius;
                let separation = sphere.w + radius;
                let centerToFloor = floorY - sphere.y;
                if (centerToFloor >= 0.0 || centerToFloor <= -separation) { continue; }
                let minimumHorizontal = sqrt(max(0.0, separation * separation - centerToFloor * centerToFloor));
                let horizontalOffset = position.xz - sphere.xz;
                let horizontal = lengthStable2(horizontalOffset);
                if (horizontal >= minimumHorizontal) { continue; }
                var direction = vec2<f32>(1.0, 0.0);
                if (horizontal > 1.0e-8) { direction = horizontalOffset * (1.0 / horizontal); }
                let projectedHorizontal = sphere.xz + direction * minimumHorizontal;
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
        let dtSquared = params.fluid.z * params.fluid.z;
        let velocityStep = velocity * params.fluid.z;
        let gravityStep = params.gravityAndRestDensity.xyz * dtSquared;
        let position = (vec3<f32>(particle.px, particle.py, particle.pz) + velocityStep) + gravityStep;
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
        var density = state.w * poly6(0.0, h);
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
                let difference = position - other.xyz;
                let distanceSquared = dotStable(difference, difference);
                if (distanceSquared < h * h) {
                    let distance = sqrt(distanceSquared);
                    density += other.w * poly6(distanceSquared, h);
                    let gradient = spikyGradient(difference, distance, h) * (other.w / restDensity);
                    gradientSum += gradient;
                    gradientSquares += dotStable(gradient, gradient);
                }
            }
        }
        let constraint = density / restDensity - 1.02;
        let gradientSumSquares = dotStable(gradientSum, gradientSum);
        lambdas.values[i] = -max(0.0, constraint) /
            ((gradientSquares + gradientSumSquares) + 1.0e-6);
        return;
    }
    if (mode == 4u) {
        if (i >= particleCount) { return; }
        let state = stateAt(i, predictedIndex);
        let position = state.xyz;
        let h = params.fluid.x;
        let restDensity = params.gravityAndRestDensity.w;
        let reference = max(poly6((0.3 * h) * (0.3 * h), h), 1.0e-6);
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
                let difference = position - other.xyz;
                let distanceSquared = dotStable(difference, difference);
                if (distanceSquared < h * h) {
                    let distance = sqrt(distanceSquared);
                    let ratio = poly6(distance * distance, h) / reference;
                    let ratioSquared = ratio * ratio;
                    let ratioFourth = ratioSquared * ratioSquared;
                    let artificialPressure = -0.00001 * ratioFourth;
                    let pressure = (lambdas.values[i] + lambdas.values[j]) + artificialPressure;
                    let correctionScale = (other.w * pressure) / restDensity;
                    delta += spikyGradient(difference, distance, h) * correctionScale;
                }
            }
        }
        let obstacleCount = u32(params.counts.z);
        let first = projectPositionConstraints(position + delta, params.fluid.y, obstacleCount);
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
        let displacement = position - previous;
        let inverseStep = 1.0 / params.fluid.z;
        var velocity = displacement * inverseStep;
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
                        let impulseMagnitude = -original.massKg * (1.0 + damping) * incoming;
                        let impulse = normal * impulseMagnitude;
                        let inverseMass = 1.0 / original.massKg;
                        velocity += impulse * inverseMass;
                    }
                } else if (normalSpeed < 0.0) {
                    velocity -= normal * ((1.0 + damping) * normalSpeed);
                }
            }
        }
        for (var axis = 0u; axis < 3u; axis += 1u) {
            if ((position[axis] <= params.boundsMinimum[axis] + radius + 1.0e-5 && velocity[axis] < 0.0) ||
                (position[axis] >= params.boundsMaximum[axis] - radius - 1.0e-5 && velocity[axis] > 0.0)) {
                velocity[axis] *= -damping;
            }
        }
        outputParticles.particles[i] = Particle(position.x, position.y, position.z,
            velocity.x, velocity.y, velocity.z, original.massKg);
    }
}
