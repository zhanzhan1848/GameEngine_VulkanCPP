struct ParameterBuffer {
    containerMinimum: vec4<f32>,
    containerMaximum: vec4<f32>,
    gravity: vec4<f32>,
    stepAndBuoyancy: vec4<f32>,
    collisionAndCount: vec4<f32>,
    obstacleMinimum: vec4<f32>,
    obstacleMaximum: vec4<f32>,
}
struct Particle {
    px: f32, py: f32, pz: f32,
    vx: f32, vy: f32, vz: f32,
    massKg: f32, radiusMeters: f32, temperatureKelvin: f32,
}
struct ParticleBuffer { particles: array<Particle> }
struct Projection { position: vec3<f32>, valid: bool }

@group(0) @binding(0) var<storage, read_write> particles: ParticleBuffer;
@group(0) @binding(1) var<storage, read> params: ParameterBuffer;

fn insideContainer(p: vec3<f32>, radius: f32) -> bool {
    for (var axis = 0u; axis < 3u; axis++) {
        if (p[axis] < params.containerMinimum[axis] + radius - 1e-5 ||
            p[axis] > params.containerMaximum[axis] - radius + 1e-5) { return false; }
    }
    return true;
}

fn projectOutsideBox(p0: vec3<f32>, radius: f32) -> Projection {
    let projectedRadius = radius + 1e-6;
    var p = p0;
    let closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    let offset = p - closest;
    let distanceSquared = dot(offset, offset);
    if (distanceSquared >= radius * radius) { return Projection(p, true); }
    let distanceToBox = sqrt(distanceSquared);
    if (distanceToBox > 1e-7) { return Projection(closest + offset * (projectedRadius / distanceToBox), true); }

    var best = p;
    var bestDistanceSquared = 3.402823466e+38;
    var found = false;
    for (var axis = 0u; axis < 3u; axis++) {
        for (var side = -1; side <= 1; side += 2) {
            var candidate = p;
            var face = params.obstacleMaximum[axis];
            if (side < 0) { face = params.obstacleMinimum[axis]; }
            candidate[axis] = face + f32(side) * projectedRadius;
            if (!insideContainer(candidate, radius)) { continue; }
            let delta = candidate - p;
            let candidateDistanceSquared = dot(delta, delta);
            if (candidateDistanceSquared < bestDistanceSquared) {
                best = candidate;
                bestDistanceSquared = candidateDistanceSquared;
                found = true;
            }
        }
    }
    return Projection(best, found);
}

fn constraintsSatisfied(p: vec3<f32>, radius: f32) -> bool {
    if (!insideContainer(p, radius)) { return false; }
    let closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    let delta = p - closest;
    let allowed = max(0.0, radius - 1e-5);
    return dot(delta, delta) >= allowed * allowed;
}

fn obstacleNormal(p: vec3<f32>) -> vec3<f32> {
    let closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    let inside = all(p >= params.obstacleMinimum.xyz) && all(p <= params.obstacleMaximum.xyz);
    if (!inside) {
        let n = p - closest;
        let lengthN = length(n);
        if (lengthN > 1e-7) { return n / lengthN; }
        return vec3<f32>(0.0);
    }
    var nearestAxis = 0u;
    var nearestDistance = 3.402823466e+38;
    var sign = 1.0;
    for (var axis = 0u; axis < 3u; axis++) {
        let low = p[axis] - params.obstacleMinimum[axis];
        let high = params.obstacleMaximum[axis] - p[axis];
        if (low < nearestDistance) { nearestDistance = low; nearestAxis = axis; sign = -1.0; }
        if (high < nearestDistance) { nearestDistance = high; nearestAxis = axis; sign = 1.0; }
    }
    var normal = vec3<f32>(0.0);
    normal[nearestAxis] = sign;
    return normal;
}

@compute @workgroup_size(64, 1, 1)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    let index = id.x;
    if (index >= u32(params.collisionAndCount.w)) { return; }
    var particle = particles.particles[index];
    let dt = params.stepAndBuoyancy.x;
    let buoyancy = params.stepAndBuoyancy.y * (particle.temperatureKelvin - params.stepAndBuoyancy.z);
    var velocity = vec3<f32>(particle.vx, particle.vy, particle.vz);
    velocity += vec3<f32>(params.gravity.x, params.gravity.y + buoyancy, params.gravity.z) * dt;
    velocity *= exp(-params.stepAndBuoyancy.w * dt);
    var position = vec3<f32>(particle.px, particle.py, particle.pz) + velocity * dt;
    let radius = particle.radiusMeters;

    if (params.collisionAndCount.z > 0.5) {
        var solved = false;
        for (var iteration = 0u; iteration < 64u; iteration++) {
            let before = position;
            for (var axis = 0u; axis < 3u; axis++) {
                position[axis] = clamp(position[axis], params.containerMinimum[axis] + radius,
                                       params.containerMaximum[axis] - radius);
            }
            let projection = projectOutsideBox(position, radius);
            if (!projection.valid) { break; }
            position = projection.position;
            if (constraintsSatisfied(position, radius)) { solved = true; break; }
            let delta = position - before;
            if (dot(delta, delta) <= 1e-14) { break; }
        }
        if (!solved && !constraintsSatisfied(position, radius)) {
            // A finite negative mass is rejected by the host validator without
            // constructing a NaN constant in Tint's compile-time evaluator.
            particle.massKg = -1.0;
            position = vec3<f32>(particle.px, particle.py, particle.pz);
        }
    } else {
        for (var axis = 0u; axis < 3u; axis++) {
            position[axis] = clamp(position[axis], params.containerMinimum[axis] + radius,
                                   params.containerMaximum[axis] - radius);
        }
    }

    for (var axis = 0u; axis < 3u; axis++) {
        let minimum = params.containerMinimum[axis] + radius;
        let maximum = params.containerMaximum[axis] - radius;
        if (position[axis] <= minimum + 1e-5 && velocity[axis] < 0.0) {
            velocity[axis] = -velocity[axis] * params.collisionAndCount.x;
        } else if (position[axis] >= maximum - 1e-5 && velocity[axis] > 0.0) {
            velocity[axis] = -velocity[axis] * params.collisionAndCount.x;
        }
    }
    if (params.collisionAndCount.z > 0.5) {
        let closest = clamp(position, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
        let distanceToBox = length(position - closest);
        if (abs(distanceToBox - radius) <= 1e-4) {
            let normal = obstacleNormal(position);
            let normalVelocity = dot(velocity, normal);
            if (normalVelocity < 0.0) {
                velocity -= normal * (1.0 + params.collisionAndCount.x) * normalVelocity;
            }
        }
    }
    particle.px = position.x; particle.py = position.y; particle.pz = position.z;
    particle.vx = velocity.x; particle.vy = velocity.y; particle.vz = velocity.z;
    particles.particles[index] = particle;
}
