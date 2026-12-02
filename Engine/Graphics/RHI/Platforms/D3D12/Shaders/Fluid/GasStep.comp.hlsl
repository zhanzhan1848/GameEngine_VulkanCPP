struct Particle {
    float px, py, pz;
    float vx, vy, vz;
    float massKg, radiusMeters, temperatureKelvin;
};

ByteAddressBuffer params : register(t1, space0);
RWByteAddressBuffer particles : register(u0, space0);
static uint3 dispatchId;

float param(uint byteOffset) { return asfloat(params.Load(byteOffset)); }
float4 param4(uint byteOffset) { return asfloat(params.Load4(byteOffset)); }

bool insideContainer(float3 p, float radius) {
    [unroll] for (uint axis = 0; axis < 3; ++axis) {
        if (p[axis] < param(axis * 4) + radius - 1e-5f ||
            p[axis] > param(16 + axis * 4) - radius + 1e-5f) return false;
    }
    return true;
}

bool projectOutsideBox(inout float3 p, float radius) {
    const float projectedRadius = radius + 1e-6f;
    const float3 obstacleMin = param4(80).xyz;
    const float3 obstacleMax = param4(96).xyz;
    const float3 closest = clamp(p, obstacleMin, obstacleMax);
    const float3 offset = p - closest;
    const float distanceSquared = dot(offset, offset);
    if (distanceSquared >= radius * radius) return true;
    const float distanceToBox = sqrt(distanceSquared);
    if (distanceToBox > 1e-7f) {
        p = closest + offset * (projectedRadius / distanceToBox);
        return true;
    }
    float3 best = p;
    float bestDistanceSquared = 3.402823466e+38f;
    bool found = false;
    [unroll] for (uint axis = 0; axis < 3; ++axis) {
        [unroll] for (int side = -1; side <= 1; side += 2) {
            float3 candidate = p;
            const float face = side < 0 ? param(80 + axis * 4) : param(96 + axis * 4);
            candidate[axis] = face + float(side) * projectedRadius;
            if (!insideContainer(candidate, radius)) continue;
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

bool constraintsSatisfied(float3 p, float radius) {
    if (!insideContainer(p, radius)) return false;
    const float3 closest = clamp(p, param4(80).xyz, param4(96).xyz);
    const float3 delta = p - closest;
    const float allowed = max(0.0f, radius - 1e-5f);
    return dot(delta, delta) >= allowed * allowed;
}

float3 obstacleNormal(float3 p) {
    const float3 obstacleMin = param4(80).xyz;
    const float3 obstacleMax = param4(96).xyz;
    const float3 closest = clamp(p, obstacleMin, obstacleMax);
    const bool inside = all(p >= obstacleMin) && all(p <= obstacleMax);
    if (!inside) {
        const float3 n = p - closest;
        const float lengthN = length(n);
        return lengthN > 1e-7f ? n / lengthN : float3(0.0f, 0.0f, 0.0f);
    }
    uint nearestAxis = 0;
    float nearestDistance = 3.402823466e+38f;
    float sign = 1.0f;
    [unroll] for (uint axis = 0; axis < 3; ++axis) {
        const float low = p[axis] - param(80 + axis * 4);
        const float high = param(96 + axis * 4) - p[axis];
        if (low < nearestDistance) { nearestDistance = low; nearestAxis = axis; sign = -1.0f; }
        if (high < nearestDistance) { nearestDistance = high; nearestAxis = axis; sign = 1.0f; }
    }
    float3 normal = float3(0.0f, 0.0f, 0.0f);
    normal[nearestAxis] = sign;
    return normal;
}

[numthreads(64, 1, 1)]
void main(uint3 id : SV_DispatchThreadID) {
    const uint index = id.x;
    if (index >= uint(param(76))) return;
    Particle p;
    const uint base = index * 36;
    p.px = asfloat(particles.Load(base + 0));
    p.py = asfloat(particles.Load(base + 4));
    p.pz = asfloat(particles.Load(base + 8));
    p.vx = asfloat(particles.Load(base + 12));
    p.vy = asfloat(particles.Load(base + 16));
    p.vz = asfloat(particles.Load(base + 20));
    p.massKg = asfloat(particles.Load(base + 24));
    p.radiusMeters = asfloat(particles.Load(base + 28));
    p.temperatureKelvin = asfloat(particles.Load(base + 32));

    const float dt = param(48);
    const float buoyancy = param(52) * (p.temperatureKelvin - param(56));
    float3 velocity = float3(p.vx, p.vy, p.vz);
    velocity += float3(param(32), param(36) + buoyancy, param(40)) * dt;
    velocity *= exp(-param(60) * dt);
    float3 position = float3(p.px, p.py, p.pz) + velocity * dt;
    const float radius = p.radiusMeters;

    if (param(72) > 0.5f) {
        bool solved = false;
        [loop] for (uint iteration = 0; iteration < 64; ++iteration) {
            const float3 before = position;
            [unroll] for (uint axis = 0; axis < 3; ++axis)
                position[axis] = clamp(position[axis], param(axis * 4) + radius,
                                       param(16 + axis * 4) - radius);
            if (!projectOutsideBox(position, radius)) break;
            if (constraintsSatisfied(position, radius)) { solved = true; break; }
            const float3 delta = position - before;
            if (dot(delta, delta) <= 1e-14f) break;
        }
        if (!solved && !constraintsSatisfied(position, radius)) position = asfloat(0x7fc00000u).xxx;
    } else {
        [unroll] for (uint axis = 0; axis < 3; ++axis)
            position[axis] = clamp(position[axis], param(axis * 4) + radius,
                                   param(16 + axis * 4) - radius);
    }

    [unroll] for (uint axis = 0; axis < 3; ++axis) {
        const float minimum = param(axis * 4) + radius;
        const float maximum = param(16 + axis * 4) - radius;
        if (position[axis] <= minimum + 1e-5f && velocity[axis] < 0.0f)
            velocity[axis] = -velocity[axis] * param(64);
        else if (position[axis] >= maximum - 1e-5f && velocity[axis] > 0.0f)
            velocity[axis] = -velocity[axis] * param(64);
    }
    if (param(72) > 0.5f) {
        const float3 closest = clamp(position, param4(80).xyz, param4(96).xyz);
        const float distanceToBox = length(position - closest);
        if (abs(distanceToBox - radius) <= 1e-4f) {
            const float3 normal = obstacleNormal(position);
            const float normalVelocity = dot(velocity, normal);
            if (normalVelocity < 0.0f)
                velocity -= normal * (1.0f + param(64)) * normalVelocity;
        }
    }
    particles.Store(base + 0, asuint(position.x));
    particles.Store(base + 4, asuint(position.y));
    particles.Store(base + 8, asuint(position.z));
    particles.Store(base + 12, asuint(velocity.x));
    particles.Store(base + 16, asuint(velocity.y));
    particles.Store(base + 20, asuint(velocity.z));
    particles.Store(base + 24, asuint(p.massKg));
    particles.Store(base + 28, asuint(p.radiusMeters));
    particles.Store(base + 32, asuint(p.temperatureKelvin));
}
