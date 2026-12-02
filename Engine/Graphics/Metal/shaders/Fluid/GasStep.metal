#include <metal_stdlib>
using namespace metal;

struct Particle {
    float px, py, pz;
    float vx, vy, vz;
    float massKg, radiusMeters, temperatureKelvin;
};

struct ParameterBuffer {
    float4 containerMinimum;
    float4 containerMaximum;
    float4 gravity;
    float4 stepAndBuoyancy;
    float4 collisionAndCount;
    float4 obstacleMinimum;
    float4 obstacleMaximum;
};

static bool insideContainer(float3 p, float radius, constant ParameterBuffer& params) {
    for (uint axis = 0; axis < 3; ++axis) {
        if (p[axis] < params.containerMinimum[axis] + radius - 1e-5f ||
            p[axis] > params.containerMaximum[axis] - radius + 1e-5f) return false;
    }
    return true;
}

static bool projectOutsideBox(thread float3& p, float radius,
                              constant ParameterBuffer& params) {
    const float projectedRadius = radius + 1e-6f;
    const float3 closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    const float3 offset = p - closest;
    const float distanceSquared = dot(offset, offset);
    if (distanceSquared >= radius * radius) return true;
    const float distanceToBox = sqrt(distanceSquared);
    if (distanceToBox > 1e-7f) {
        p = closest + offset * (projectedRadius / distanceToBox);
        return true;
    }
    float3 best = p;
    float bestDistanceSquared = INFINITY;
    bool found = false;
    for (uint axis = 0; axis < 3; ++axis) {
        for (int side = -1; side <= 1; side += 2) {
            float3 candidate = p;
            const float face = side < 0 ? params.obstacleMinimum[axis] : params.obstacleMaximum[axis];
            candidate[axis] = face + float(side) * projectedRadius;
            if (!insideContainer(candidate, radius, params)) continue;
            const float3 delta = candidate - p;
            const float candidateDistanceSquared = dot(delta, delta);
            if (candidateDistanceSquared < bestDistanceSquared) {
                best = candidate;
                bestDistanceSquared = candidateDistanceSquared;
                found = true;
            }
        }
    }
    if (!found) return false;
    p = best;
    return true;
}

static bool constraintsSatisfied(float3 p, float radius, constant ParameterBuffer& params) {
    if (!insideContainer(p, radius, params)) return false;
    const float3 closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    const float3 delta = p - closest;
    const float allowed = max(0.0f, radius - 1e-5f);
    return dot(delta, delta) >= allowed * allowed;
}

static float3 obstacleNormal(float3 p, constant ParameterBuffer& params) {
    const float3 closest = clamp(p, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
    const bool inside = all(p >= params.obstacleMinimum.xyz) && all(p <= params.obstacleMaximum.xyz);
    if (!inside) {
        const float3 n = p - closest;
        const float lengthN = length(n);
        return lengthN > 1e-7f ? n / lengthN : float3(0.0f);
    }
    uint nearestAxis = 0;
    float nearestDistance = INFINITY;
    float sign = 1.0f;
    for (uint axis = 0; axis < 3; ++axis) {
        const float low = p[axis] - params.obstacleMinimum[axis];
        const float high = params.obstacleMaximum[axis] - p[axis];
        if (low < nearestDistance) { nearestDistance = low; nearestAxis = axis; sign = -1.0f; }
        if (high < nearestDistance) { nearestDistance = high; nearestAxis = axis; sign = 1.0f; }
    }
    float3 normal = float3(0.0f);
    normal[nearestAxis] = sign;
    return normal;
}

kernel void fluid_gas_step(device Particle* particles [[buffer(0)]],
                           constant ParameterBuffer& params [[buffer(1)]],
                           uint index [[thread_position_in_grid]]) {
    if (index >= uint(params.collisionAndCount.w)) return;
    Particle particle = particles[index];
    const float dt = params.stepAndBuoyancy.x;
    const float buoyancy = params.stepAndBuoyancy.y *
                           (particle.temperatureKelvin - params.stepAndBuoyancy.z);
    float3 velocity = float3(particle.vx, particle.vy, particle.vz);
    velocity += float3(params.gravity.x, params.gravity.y + buoyancy, params.gravity.z) * dt;
    velocity *= exp(-params.stepAndBuoyancy.w * dt);
    float3 position = float3(particle.px, particle.py, particle.pz) + velocity * dt;
    const float radius = particle.radiusMeters;

    if (params.collisionAndCount.z > 0.5f) {
        bool solved = false;
        for (uint iteration = 0; iteration < 64; ++iteration) {
            const float3 before = position;
            for (uint axis = 0; axis < 3; ++axis)
                position[axis] = clamp(position[axis], params.containerMinimum[axis] + radius,
                                       params.containerMaximum[axis] - radius);
            if (!projectOutsideBox(position, radius, params)) break;
            if (constraintsSatisfied(position, radius, params)) { solved = true; break; }
            const float3 delta = position - before;
            if (dot(delta, delta) <= 1e-14f) break;
        }
        if (!solved && !constraintsSatisfied(position, radius, params)) position = float3(NAN);
    } else {
        for (uint axis = 0; axis < 3; ++axis)
            position[axis] = clamp(position[axis], params.containerMinimum[axis] + radius,
                                   params.containerMaximum[axis] - radius);
    }

    for (uint axis = 0; axis < 3; ++axis) {
        const float minimum = params.containerMinimum[axis] + radius;
        const float maximum = params.containerMaximum[axis] - radius;
        if (position[axis] <= minimum + 1e-5f && velocity[axis] < 0.0f)
            velocity[axis] = -velocity[axis] * params.collisionAndCount.x;
        else if (position[axis] >= maximum - 1e-5f && velocity[axis] > 0.0f)
            velocity[axis] = -velocity[axis] * params.collisionAndCount.x;
    }
    if (params.collisionAndCount.z > 0.5f) {
        const float3 closest = clamp(position, params.obstacleMinimum.xyz, params.obstacleMaximum.xyz);
        const float distanceToBox = length(position - closest);
        if (abs(distanceToBox - radius) <= 1e-4f) {
            const float3 normal = obstacleNormal(position, params);
            const float normalVelocity = dot(velocity, normal);
            if (normalVelocity < 0.0f)
                velocity -= normal * (1.0f + params.collisionAndCount.x) * normalVelocity;
        }
    }
    particle.px = position.x; particle.py = position.y; particle.pz = position.z;
    particle.vx = velocity.x; particle.vy = velocity.y; particle.vz = velocity.z;
    particles[index] = particle;
}
