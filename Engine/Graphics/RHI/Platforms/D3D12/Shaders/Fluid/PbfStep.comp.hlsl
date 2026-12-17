struct Sphere
{
    float4 centerRadius;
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

static const uint3 gl_WorkGroupSize = uint3(64u, 1u, 1u);

ByteAddressBuffer params : register(t1, space0);
ByteAddressBuffer _203 : register(t2, space0);
RWByteAddressBuffer _375 : register(u0, space0);

static uint3 gl_LocalInvocationID;
struct SPIRV_Cross_Input
{
    uint3 gl_LocalInvocationID : SV_GroupThreadID;
};

groupshared float4 predictedMass[64];
groupshared float lambda[64];

float poly6(float distanceSquared, float radius)
{
    float radiusSquared = radius * radius;
    if (distanceSquared >= radiusSquared)
    {
        return 0.0f;
    }
    float term = radiusSquared - distanceSquared;
    return (((315.0f / (201.0619354248046875f * pow(radius, 9.0f))) * term) * term) * term;
}

float3 spikyGradient(float3 difference, float _distance, float radius)
{
    if ((_distance <= 9.9999999747524270787835121154785e-07f) || (_distance >= radius))
    {
        return 0.0f.xxx;
    }
    float coefficient = (-45.0f) / (3.1415927410125732421875f * pow(radius, 6.0f));
    return difference * (((coefficient * (radius - _distance)) * (radius - _distance)) / _distance);
}

float3 safeNormal(float3 value, float magnitude)
{
    float3 _111;
    if (magnitude > 9.9999999392252902907785028219223e-09f)
    {
        _111 = value / magnitude.xxx;
    }
    else
    {
        _111 = float3(0.0f, 1.0f, 0.0f);
    }
    return _111;
}

bool positionFeasible(float3 position, float radius, uint obstacleCount)
{
    for (uint axis = 0u; axis < 3u; axis++)
    {
        bool _166 = position[axis] < ((asfloat(params.Load(axis * 4 + 0)) + radius) - 9.9999997473787516355514526367188e-06f);
        bool _181;
        if (!_166)
        {
            _181 = position[axis] > ((asfloat(params.Load(axis * 4 + 16)) - radius) + 9.9999997473787516355514526367188e-06f);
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
        float4 sphere = asfloat(_203.Load4(j * 16 + 0));
        if (length(position - sphere.xyz) < ((sphere.w + radius) - 9.9999997473787516355514526367188e-06f))
        {
            return false;
        }
    }
    return true;
}

bool projectPositionConstraints(inout float3 position, float radius, uint obstacleCount)
{
    for (uint iteration = 0u; iteration < 64u; iteration++)
    {
        float3 before = position;
        position = clamp(position, asfloat(params.Load4(0)).xyz + radius.xxx, asfloat(params.Load4(16)).xyz - radius.xxx);
        for (uint j = 0u; j < obstacleCount; j++)
        {
            float4 sphere = asfloat(_203.Load4(j * 16 + 0));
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
        if (positionFeasible(param_2, param_3, param_4))
        {
            return true;
        }
        float3 motion = position - before;
        if (dot(motion, motion) <= 9.9999998245167004418121337039338e-15f)
        {
            break;
        }
    }
    float3 param_5 = position;
    float param_6 = radius;
    uint param_7 = obstacleCount;
    return positionFeasible(param_5, param_6, param_7);
}

float3 quantizePosition(float3 value)
{
    return (sign(value) * floor((abs(value) / 1.52587890625e-05f.xxx) + 0.5f.xxx)) * 1.52587890625e-05f;
}

void main_inner()
{
    uint i = gl_LocalInvocationID.x;
    uint count = uint(asfloat(params.Load(64)));
    bool live = i < count;
    float h = asfloat(params.Load(48));
    float radius = asfloat(params.Load(52));
    float dt = asfloat(params.Load(56));
    float damping = asfloat(params.Load(60));
    float restDensity = asfloat(params.Load(44));
    float3 previous = 0.0f.xxx;
    if (live)
    {
        Particle _379;
        _379.px = asfloat(_375.Load(i * 28 + 0));
        _379.py = asfloat(_375.Load(i * 28 + 4));
        _379.pz = asfloat(_375.Load(i * 28 + 8));
        _379.vx = asfloat(_375.Load(i * 28 + 12));
        _379.vy = asfloat(_375.Load(i * 28 + 16));
        _379.vz = asfloat(_375.Load(i * 28 + 20));
        _379.massKg = asfloat(_375.Load(i * 28 + 24));
        Particle p;
        p.px = _379.px;
        p.py = _379.py;
        p.pz = _379.pz;
        p.vx = _379.vx;
        p.vy = _379.vy;
        p.vz = _379.vz;
        p.massKg = _379.massKg;
        previous = float3(p.px, p.py, p.pz);
        predictedMass[i] = float4((previous + (float3(p.vx, p.vy, p.vz) * dt)) + (asfloat(params.Load4(32)).xyz * (dt * dt)), p.massKg);
    }
    GroupMemoryBarrierWithGroupSync();
    float param = (0.0900000035762786865234375f * h) * h;
    float param_1 = h;
    float reference = max(poly6(param, param_1), 9.9999999747524270787835121154785e-07f);
    for (uint iteration = 0u; iteration < 32u; iteration++)
    {
        bool _464;
        if (live)
        {
            _464 = iteration < uint(asfloat(params.Load(68)));
        }
        else
        {
            _464 = live;
        }
        bool solve = _464;
        if (solve)
        {
            float param_2 = 0.0f;
            float param_3 = h;
            float density = predictedMass[i].w * poly6(param_2, param_3);
            float3 gradientSum = 0.0f.xxx;
            float gradientSquares = 0.0f;
            for (uint j = 0u; j < count; j++)
            {
                if (j == i)
                {
                    continue;
                }
                float3 d = predictedMass[i].xyz - predictedMass[j].xyz;
                float param_4 = dot(d, d);
                float param_5 = h;
                density += (predictedMass[j].w * poly6(param_4, param_5));
                float3 param_6 = d;
                float param_7 = length(d);
                float param_8 = h;
                float3 grad = spikyGradient(param_6, param_7, param_8) * (predictedMass[j].w / restDensity);
                gradientSum += grad;
                gradientSquares += dot(grad, grad);
            }
            lambda[i] = (-max(0.0f, (density / restDensity) - 1.02f)) / ((gradientSquares + dot(gradientSum, gradientSum)) + 9.9999999747524270787835121154785e-07f);
        }
        GroupMemoryBarrierWithGroupSync();
        float3 delta = 0.0f.xxx;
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
                float pressure = (lambda[i] + lambda[j_1]) - (0.0000099999997473787516355514526367f * pow(ratio, 4.0f));
                float3 param_11 = d_1;
                float param_12 = _distance;
                float param_13 = h;
                delta += (spikyGradient(param_11, param_12, param_13) * ((predictedMass[j_1].w * pressure) / restDensity));
            }
        }
        GroupMemoryBarrierWithGroupSync();
        if (solve)
        {
            uint obstacleCount = uint(asfloat(params.Load(72)));
            float3 position = predictedMass[i].xyz + delta;
            float3 param_14 = position;
            float param_15 = radius;
            uint param_16 = obstacleCount;
            bool _663 = projectPositionConstraints(param_14, param_15, param_16);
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
                bool _677 = projectPositionConstraints(param_18, param_19, param_20);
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
                position = asfloat(2143289344u).xxx;
            }
            predictedMass[i].x = position.x;
            predictedMass[i].y = position.y;
            predictedMass[i].z = position.z;
        }
        GroupMemoryBarrierWithGroupSync();
    }
    if (live)
    {
        float3 position_1 = predictedMass[i].xyz;
        float3 velocity = (position_1 - previous) / dt.xxx;
        for (uint j_2 = 0u; j_2 < uint(asfloat(params.Load(72))); j_2++)
        {
            float4 sphere = asfloat(_203.Load4(j_2 * 16 + 0));
            float3 d_2 = position_1 - sphere.xyz;
            float _distance_1 = length(d_2);
            float3 param_21 = d_2;
            float param_22 = _distance_1;
            float3 n = safeNormal(param_21, param_22);
            float normalSpeed = dot(velocity, n);
            if ((_distance_1 <= ((sphere.w + radius) + 9.9999997473787516355514526367188e-06f)) && (normalSpeed < 0.0f))
            {
                velocity -= (n * ((1.0f + damping) * normalSpeed));
            }
        }
        for (uint axis = 0u; axis < 3u; axis++)
        {
            bool _784 = position_1[axis] <= ((asfloat(params.Load(axis * 4 + 0)) + radius) + 9.9999997473787516355514526367188e-06f);
            bool _791;
            if (_784)
            {
                _791 = velocity[axis] < 0.0f;
            }
            else
            {
                _791 = _784;
            }
            bool _812;
            if (!_791)
            {
                bool _804 = position_1[axis] >= ((asfloat(params.Load(axis * 4 + 16)) - radius) - 9.9999997473787516355514526367188e-06f);
                bool _811;
                if (_804)
                {
                    _811 = velocity[axis] > 0.0f;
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
        _375.Store(i * 28 + 0, asuint(position_1.x));
        _375.Store(i * 28 + 4, asuint(position_1.y));
        _375.Store(i * 28 + 8, asuint(position_1.z));
        _375.Store(i * 28 + 12, asuint(velocity.x));
        _375.Store(i * 28 + 16, asuint(velocity.y));
        _375.Store(i * 28 + 20, asuint(velocity.z));
    }
}

[numthreads(64, 1, 1)]
void main(SPIRV_Cross_Input stage_input)
{
    gl_LocalInvocationID = stage_input.gl_LocalInvocationID;
    main_inner();
}
