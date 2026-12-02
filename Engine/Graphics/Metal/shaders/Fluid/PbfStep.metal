#pragma clang diagnostic ignored "-Wmissing-prototypes"
#pragma clang diagnostic ignored "-Wmissing-braces"

#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;

template<typename T, size_t Num>
struct spvUnsafeArray
{
    T elements[Num ? Num : 1];

    thread T& operator [] (size_t pos) thread
    {
        return elements[pos];
    }
    constexpr const thread T& operator [] (size_t pos) const thread
    {
        return elements[pos];
    }

    device T& operator [] (size_t pos) device
    {
        return elements[pos];
    }
    constexpr const device T& operator [] (size_t pos) const device
    {
        return elements[pos];
    }

    constexpr const constant T& operator [] (size_t pos) const constant
    {
        return elements[pos];
    }

    threadgroup T& operator [] (size_t pos) threadgroup
    {
        return elements[pos];
    }
    constexpr const threadgroup T& operator [] (size_t pos) const threadgroup
    {
        return elements[pos];
    }
};

struct ParameterBuffer
{
    float4 boundsMinimum;
    float4 boundsMaximum;
    float4 gravityAndRestDensity;
    float4 fluid;
    float4 counts;
};

struct Sphere
{
    float4 centerRadius;
};

struct ObstacleBuffer
{
    Sphere obstacles[1];
};

struct Particle
{
    float px;
    float py;
    float pz;
    float vx;
    float vy;
    float vz;
    float massKg;
};

struct Particle_1
{
    float px;
    float py;
    float pz;
    float vx;
    float vy;
    float vz;
    float massKg;
};

struct ParticleBuffer
{
    Particle_1 particles[1];
};

constant uint3 gl_WorkGroupSize [[maybe_unused]] = uint3(64u, 1u, 1u);

static inline __attribute__((always_inline))
float poly6(thread const float& distanceSquared, thread const float& radius)
{
    float radiusSquared = radius * radius;
    if (distanceSquared >= radiusSquared)
    {
        return 0.0;
    }
    float term = radiusSquared - distanceSquared;
    return (((315.0 / (201.0619354248046875 * powr(radius, 9.0))) * term) * term) * term;
}

static inline __attribute__((always_inline))
float3 spikyGradient(thread const float3& difference, thread const float& _distance, thread const float& radius)
{
    if ((_distance <= 9.9999999747524270787835121154785e-07) || (_distance >= radius))
    {
        return float3(0.0);
    }
    float coefficient = (-45.0) / (3.1415927410125732421875 * powr(radius, 6.0));
    return difference * (((coefficient * (radius - _distance)) * (radius - _distance)) / _distance);
}

static inline __attribute__((always_inline))
float3 safeNormal(thread const float3& value, thread const float& magnitude)
{
    float3 _111;
    if (magnitude > 9.9999999392252902907785028219223e-09)
    {
        _111 = value / float3(magnitude);
    }
    else
    {
        _111 = float3(0.0, 1.0, 0.0);
    }
    return _111;
}

static inline __attribute__((always_inline))
bool positionFeasible(thread const float3& position, thread const float& radius, thread const uint& obstacleCount, device ParameterBuffer& params, device ObstacleBuffer& _203)
{
    for (uint axis = 0u; axis < 3u; axis++)
    {
        bool _166 = position[axis] < ((((device float*)&params.boundsMinimum)[axis] + radius) - 9.9999997473787516355514526367188e-06);
        bool _181;
        if (!_166)
        {
            _181 = position[axis] > ((((device float*)&params.boundsMaximum)[axis] - radius) + 9.9999997473787516355514526367188e-06);
        }
        else
        {
            _181 = _166;
        }
        if (_181)
        {
            return false;
        }
    }
    for (uint j = 0u; j < obstacleCount; j++)
    {
        float4 sphere = _203.obstacles[j].centerRadius;
        if (length(position - sphere.xyz) < ((sphere.w + radius) - 9.9999997473787516355514526367188e-06))
        {
            return false;
        }
    }
    return true;
}

static inline __attribute__((always_inline))
bool projectPositionConstraints(thread float3& position, thread const float& radius, thread const uint& obstacleCount, device ParameterBuffer& params, device ObstacleBuffer& _203)
{
    for (uint iteration = 0u; iteration < 64u; iteration++)
    {
        float3 before = position;
        position = fast::clamp(position, params.boundsMinimum.xyz + float3(radius), params.boundsMaximum.xyz - float3(radius));
        for (uint j = 0u; j < obstacleCount; j++)
        {
            float4 sphere = _203.obstacles[j].centerRadius;
            float3 offset = position - sphere.xyz;
            float _distance = length(offset);
            float minimumDistance = sphere.w + radius;
            if (_distance < minimumDistance)
            {
                float3 param = offset;
                float param_1 = _distance;
                position = sphere.xyz + (safeNormal(param, param_1) * minimumDistance);
            }
        }
        float3 param_2 = position;
        float param_3 = radius;
        uint param_4 = obstacleCount;
        if (positionFeasible(param_2, param_3, param_4, params, _203))
        {
            return true;
        }
        float3 motion = position - before;
        if (dot(motion, motion) <= 9.9999998245167004418121337039338e-15)
        {
            break;
        }
    }
    float3 param_5 = position;
    float param_6 = radius;
    uint param_7 = obstacleCount;
    return positionFeasible(param_5, param_6, param_7, params, _203);
}

static inline __attribute__((always_inline))
float3 quantizePosition(thread const float3& value)
{
    return (sign(value) * floor((abs(value) / float3(1.52587890625e-05)) + float3(0.5))) * 1.52587890625e-05;
}

kernel void fluid_pbf_step(device ParameterBuffer& params [[buffer(1)]], device ObstacleBuffer& _203 [[buffer(2)]], device ParticleBuffer& _375 [[buffer(0)]], uint3 gl_LocalInvocationID [[thread_position_in_threadgroup]])
{
    threadgroup spvUnsafeArray<float4, 64> predictedMass;
    threadgroup spvUnsafeArray<float, 64> lambda;
    uint i = gl_LocalInvocationID.x;
    uint count = uint(((device float*)&params.counts)[0u]);
    bool live = i < count;
    float h = ((device float*)&params.fluid)[0u];
    float radius = ((device float*)&params.fluid)[1u];
    float dt = ((device float*)&params.fluid)[2u];
    float damping = ((device float*)&params.fluid)[3u];
    float restDensity = ((device float*)&params.gravityAndRestDensity)[3u];
    float3 previous = float3(0.0);
    if (live)
    {
        Particle p;
        p.px = _375.particles[i].px;
        p.py = _375.particles[i].py;
        p.pz = _375.particles[i].pz;
        p.vx = _375.particles[i].vx;
        p.vy = _375.particles[i].vy;
        p.vz = _375.particles[i].vz;
        p.massKg = _375.particles[i].massKg;
        previous = float3(p.px, p.py, p.pz);
        predictedMass[i] = float4((previous + (float3(p.vx, p.vy, p.vz) * dt)) + (params.gravityAndRestDensity.xyz * (dt * dt)), p.massKg);
    }
    threadgroup_barrier(mem_flags::mem_threadgroup);
    float param = (0.0900000035762786865234375 * h) * h;
    float param_1 = h;
    float reference = fast::max(poly6(param, param_1), 9.9999999747524270787835121154785e-07);
    for (uint iteration = 0u; iteration < 32u; iteration++)
    {
        bool _464;
        if (live)
        {
            _464 = iteration < uint(((device float*)&params.counts)[1u]);
        }
        else
        {
            _464 = live;
        }
        bool solve = _464;
        if (solve)
        {
            float param_2 = 0.0;
            float param_3 = h;
            float density = ((threadgroup float*)&predictedMass[i])[3u] * poly6(param_2, param_3);
            float3 gradientSum = float3(0.0);
            float gradientSquares = 0.0;
            for (uint j = 0u; j < count; j++)
            {
                if (j == i)
                {
                    continue;
                }
                float3 d = predictedMass[i].xyz - predictedMass[j].xyz;
                float param_4 = dot(d, d);
                float param_5 = h;
                density += (((threadgroup float*)&predictedMass[j])[3u] * poly6(param_4, param_5));
                float3 param_6 = d;
                float param_7 = length(d);
                float param_8 = h;
                float3 grad = spikyGradient(param_6, param_7, param_8) * (((threadgroup float*)&predictedMass[j])[3u] / restDensity);
                gradientSum += grad;
                gradientSquares += dot(grad, grad);
            }
            lambda[i] = (-fast::max(0.0, (density / restDensity) - 1.02)) / ((gradientSquares + dot(gradientSum, gradientSum)) + 9.9999999747524270787835121154785e-07);
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        float3 delta = float3(0.0);
        if (solve)
        {
            for (uint j_1 = 0u; j_1 < count; j_1++)
            {
                if (j_1 == i)
                {
                    continue;
                }
                float3 d_1 = predictedMass[i].xyz - predictedMass[j_1].xyz;
                float _distance = length(d_1);
                if (_distance >= h)
                {
                    continue;
                }
                float param_9 = _distance * _distance;
                float param_10 = h;
                float ratio = poly6(param_9, param_10) / reference;
                float pressure = (lambda[i] + lambda[j_1]) - (0.0000099999997473787516355514526367 * powr(ratio, 4.0));
                float3 param_11 = d_1;
                float param_12 = _distance;
                float param_13 = h;
                delta += (spikyGradient(param_11, param_12, param_13) * ((((threadgroup float*)&predictedMass[j_1])[3u] * pressure) / restDensity));
            }
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
        if (solve)
        {
            uint obstacleCount = uint(((device float*)&params.counts)[2u]);
            float3 position = predictedMass[i].xyz + delta;
            float3 param_14 = position;
            float param_15 = radius;
            uint param_16 = obstacleCount;
            bool _663 = projectPositionConstraints(param_14, param_15, param_16, params, _203);
            position = param_14;
            bool valid = _663;
            float3 param_17 = position;
            position = quantizePosition(param_17);
            bool _679;
            if (valid)
            {
                float3 param_18 = position;
                float param_19 = radius;
                uint param_20 = obstacleCount;
                bool _677 = projectPositionConstraints(param_18, param_19, param_20, params, _203);
                position = param_18;
                _679 = _677;
            }
            else
            {
                _679 = valid;
            }
            valid = _679;
            if (!valid)
            {
                position = float3(as_type<float>(2143289344u));
            }
            ((threadgroup float*)&predictedMass[i])[0u] = position.x;
            ((threadgroup float*)&predictedMass[i])[1u] = position.y;
            ((threadgroup float*)&predictedMass[i])[2u] = position.z;
        }
        threadgroup_barrier(mem_flags::mem_threadgroup);
    }
    if (live)
    {
        float3 position_1 = predictedMass[i].xyz;
        float3 velocity = (position_1 - previous) / float3(dt);
        for (uint j_2 = 0u; j_2 < uint(((device float*)&params.counts)[2u]); j_2++)
        {
            float4 sphere = _203.obstacles[j_2].centerRadius;
            float3 d_2 = position_1 - sphere.xyz;
            float _distance_1 = length(d_2);
            float3 param_21 = d_2;
            float param_22 = _distance_1;
            float3 n = safeNormal(param_21, param_22);
            float normalSpeed = dot(velocity, n);
            if ((_distance_1 <= ((sphere.w + radius) + 9.9999997473787516355514526367188e-06)) && (normalSpeed < 0.0))
            {
                velocity -= (n * ((1.0 + damping) * normalSpeed));
            }
        }
        for (uint axis = 0u; axis < 3u; axis++)
        {
            bool _784 = position_1[axis] <= ((((device float*)&params.boundsMinimum)[axis] + radius) + 9.9999997473787516355514526367188e-06);
            bool _791;
            if (_784)
            {
                _791 = velocity[axis] < 0.0;
            }
            else
            {
                _791 = _784;
            }
            bool _812;
            if (!_791)
            {
                bool _804 = position_1[axis] >= ((((device float*)&params.boundsMaximum)[axis] - radius) - 9.9999997473787516355514526367188e-06);
                bool _811;
                if (_804)
                {
                    _811 = velocity[axis] > 0.0;
                }
                else
                {
                    _811 = _804;
                }
                _812 = _811;
            }
            else
            {
                _812 = _791;
            }
            if (_812)
            {
                velocity[axis] *= (-damping);
            }
        }
        _375.particles[i].px = position_1.x;
        _375.particles[i].py = position_1.y;
        _375.particles[i].pz = position_1.z;
        _375.particles[i].vx = velocity.x;
        _375.particles[i].vy = velocity.y;
        _375.particles[i].vz = velocity.z;
    }
}
