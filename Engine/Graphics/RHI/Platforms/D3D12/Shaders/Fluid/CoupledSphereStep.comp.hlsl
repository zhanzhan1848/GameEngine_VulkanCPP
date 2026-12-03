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

static const uint3 gl_WorkGroupSize = uint3(1u, 1u, 1u);

ByteAddressBuffer params : register(t2, space0);
ByteAddressBuffer _679 : register(t0, space0);
RWByteAddressBuffer _1301 : register(u1, space0);
RWByteAddressBuffer _1460 : register(u3, space0);

float squaredLength(float2 value)
{
    precise float _354 = value.x * value.x;
    precise float _359 = value.y * value.y;
    precise float _360 = _354 + _359;
    return _360;
}

uint waterSurfaceSector(float dx, float dz)
{
    if (dz == 0.0f)
    {
        return (dx < 0.0f) ? 6u : 0u;
    }
    if (dx == 0.0f)
    {
        return (dz > 0.0f) ? 3u : 9u;
    }
    float ax = abs(dx);
    float az = abs(dz);
    if ((dx > 0.0f) && (dz > 0.0f))
    {
        uint _489;
        if (az < (ax * 0.57735025882720947265625f))
        {
            _489 = 0u;
        }
        else
        {
            _489 = (az < (ax * 1.73205077648162841796875f)) ? 1u : 2u;
        }
        return _489;
    }
    if ((dx < 0.0f) && (dz > 0.0f))
    {
        uint _512;
        if (ax < (az * 0.57735025882720947265625f))
        {
            _512 = 3u;
        }
        else
        {
            _512 = (ax < (az * 1.73205077648162841796875f)) ? 4u : 5u;
        }
        return _512;
    }
    if ((dx < 0.0f) && (dz < 0.0f))
    {
        uint _536;
        if (az < (ax * 0.57735025882720947265625f))
        {
            _536 = 6u;
        }
        else
        {
            _536 = (az < (ax * 1.73205077648162841796875f)) ? 7u : 8u;
        }
        return _536;
    }
    uint _553;
    if (ax < (az * 0.57735025882720947265625f))
    {
        _553 = 9u;
    }
    else
    {
        _553 = (ax < (az * 1.73205077648162841796875f)) ? 10u : 11u;
    }
    return _553;
}

float squaredLength(float3 value)
{
    precise float _335 = value.x * value.x;
    precise float _340 = value.y * value.y;
    precise float _341 = _335 + _340;
    precise float _346 = value.z * value.z;
    precise float _347 = _341 + _346;
    return _347;
}

float fluidDivide(float a, float b)
{
    uint aBits = asuint(a);
    uint bBits = asuint(b);
    int aExponent = int((aBits >> 23u) & 255u);
    int bExponent = int((bBits >> 23u) & 255u);
    uint numerator = (aBits & 8388607u) | 8388608u;
    uint denominator = (bBits & 8388607u) | 8388608u;
    uint shift = uint(numerator < denominator);
    int exponent = ((aExponent - bExponent) - int(shift)) + 127;
    if ((((((aExponent == 0) || (aExponent == 255)) || (bExponent == 0)) || (bExponent == 255)) || (exponent <= 0)) || (exponent >= 255))
    {
        return a / b;
    }
    float estimate = float(numerator << shift) / float(denominator);
    uint quotient = uint(estimate * 8388608.0f);
    int residual = int((numerator << (23u + shift)) - (quotient * denominator));
    int twiceResidual = 2 * residual;
    for (;;)
    {
        bool _260 = twiceResidual > int(denominator);
        bool _274;
        if (!_260)
        {
            bool _267 = twiceResidual == int(denominator);
            bool _273;
            if (_267)
            {
                _273 = (quotient & 1u) != 0u;
            }
            else
            {
                _273 = _267;
            }
            _274 = _273;
        }
        else
        {
            _274 = _260;
        }
        if (_274)
        {
            twiceResidual -= int(2u * denominator);
            quotient++;
            continue;
        }
        else
        {
            break;
        }
    }
    for (;;)
    {
        bool _291 = twiceResidual < (-int(denominator));
        bool _306;
        if (!_291)
        {
            bool _299 = twiceResidual == (-int(denominator));
            bool _305;
            if (_299)
            {
                _305 = (quotient & 1u) != 0u;
            }
            else
            {
                _305 = _299;
            }
            _306 = _305;
        }
        else
        {
            _306 = _291;
        }
        if (_306)
        {
            twiceResidual += int(2u * denominator);
            quotient--;
            continue;
        }
        else
        {
            break;
        }
    }
    uint magnitude = ((uint(exponent) - 1u) << 23u) + quotient;
    return asfloat(((aBits ^ bBits) & 2147483648u) | magnitude);
}

float fluidSqrt(float value)
{
    uint bits = asuint(value);
    if ((bits < 8388608u) || (bits >= 2139095040u))
    {
        return sqrt(value);
    }
    int exponent = int(bits >> 23u) - 127;
    uint odd = uint(exponent) & 1u;
    uint mantissa = (bits & 8388607u) | 8388608u;
    float normalized = asfloat(((127u + odd) << 23u) | (bits & 8388607u));
    uint root = uint(sqrt(normalized) * 8388608.0f);
    int residual = int((mantissa << (23u + odd)) - (root * root));
    while (residual > int(root))
    {
        residual -= int((2u * root) + 1u);
        root++;
    }
    while (residual < (1 - int(root)))
    {
        residual += int((2u * root) - 1u);
        root--;
    }
    uint resultExponent = uint(((exponent - int(odd)) / 2) + 127);
    return asfloat(((resultExponent - 1u) << 23u) + root);
}

float oneMinusExpNeg(float x)
{
    float _366;
    if (x <= 0.125f)
    {
        precise float _381 = x * 0.001388888922519981861114501953125f;
        precise float _382 = 0.008333333767950534820556640625f - _381;
        precise float _383 = x * _382;
        precise float _384 = (-0.0416666679084300994873046875f) + _383;
        precise float _385 = x * _384;
        precise float _386 = 0.16666667163372039794921875f + _385;
        precise float _387 = x * _386;
        precise float _388 = (-0.5f) + _387;
        precise float _389 = x * _388;
        precise float _390 = 1.0f + _389;
        precise float _391 = x * _390;
        _366 = _391;
    }
    else
    {
        precise float _396 = 1.0f - exp(-x);
        _366 = _396;
    }
    return _366;
}

float quantizeCouplingImpulse(float value)
{
    precise float _403 = value * 65536.0f;
    float scaled = _403;
    float _408;
    if (scaled >= 0.0f)
    {
        precise float _413 = scaled + 0.5f;
        _408 = floor(_413);
    }
    else
    {
        precise float _418 = (-scaled) + 0.5f;
        _408 = -floor(_418);
    }
    float rounded = _408;
    precise float _424 = rounded * 1.52587890625e-05f;
    return _424;
}

uint couplingDistanceKey(float distanceSquared)
{
    precise float _570 = distanceSquared * 1048576.0f;
    float scaled = _570;
    uint base = uint(scaled);
    return base + uint((scaled - float(base)) >= 0.5f);
}

float quantizeCouplingDeltaVelocity(float value)
{
    precise float _430 = value * 262144.0f;
    float scaled = _430;
    float _434;
    if (scaled >= 0.0f)
    {
        precise float _438 = scaled + 0.5f;
        _434 = floor(_438);
    }
    else
    {
        precise float _443 = (-scaled) + 0.5f;
        _434 = -floor(_443);
    }
    float rounded = _434;
    precise float _449 = rounded * 3.814697265625e-06f;
    return _449;
}

void comp_main()
{
    uint count = params.Load(112);
    float3 center = asfloat(params.Load4(48)).xyz;
    float3 velocity = asfloat(params.Load4(64)).xyz;
    float radius = asfloat(params.Load(36));
    float mass = asfloat(params.Load(40));
    float spacing = asfloat(params.Load(4));
    float particleRadius = asfloat(params.Load(8));
    float initialSurface = asfloat(params.Load(0));
    float dt = asfloat(params.Load(16));
    float density = asfloat(params.Load(20));
    float3 gravity = float3(asfloat(params.Load(24)), asfloat(params.Load(28)), asfloat(params.Load(32)));
    float sectorHeights[12];
    for (uint i = 0u; i < 12u; i++)
    {
        sectorHeights[i] = -3.4028234663852885981170418348452e+38f;
    }
    precise float _655 = 0.5f * spacing;
    precise float _656 = radius + _655;
    float inner = _656;
    precise float _660 = 2.5f * radius;
    precise float _662 = _660 + spacing;
    float outer = _662;
    Particle p;
    for (uint i_1 = 0u; i_1 < count; i_1++)
    {
        Particle _683;
        _683.px = asfloat(_679.Load(i_1 * 28 + 0));
        _683.py = asfloat(_679.Load(i_1 * 28 + 4));
        _683.pz = asfloat(_679.Load(i_1 * 28 + 8));
        _683.vx = asfloat(_679.Load(i_1 * 28 + 12));
        _683.vy = asfloat(_679.Load(i_1 * 28 + 16));
        _683.vz = asfloat(_679.Load(i_1 * 28 + 20));
        _683.massKg = asfloat(_679.Load(i_1 * 28 + 24));
        p.px = _683.px;
        p.py = _683.py;
        p.pz = _683.pz;
        p.vx = _683.vx;
        p.vy = _683.vy;
        p.vz = _683.vz;
        p.massKg = _683.massKg;
        precise float _705 = p.px - center.x;
        precise float _710 = p.pz - center.z;
        float2 d = float2(_705, _710);
        float2 param = d;
        float d2 = squaredLength(param);
        bool _720 = d2 < (inner * inner);
        bool _729;
        if (!_720)
        {
            _729 = d2 > (outer * outer);
        }
        else
        {
            _729 = _720;
        }
        bool _739;
        if (!_729)
        {
            _739 = p.py > (initialSurface + 0.20000000298023223876953125f);
        }
        else
        {
            _739 = _729;
        }
        if (_739)
        {
            continue;
        }
        float param_1 = d.x;
        float param_2 = d.y;
        uint sector = waterSurfaceSector(param_1, param_2);
        sectorHeights[sector] = max(sectorHeights[sector], p.py);
    }
    uint validCount = 0u;
    float valid[12];
    for (uint i_2 = 0u; i_2 < 12u; i_2++)
    {
        if (sectorHeights[i_2] > (-3.0000000054977557577780399428115e+38f))
        {
            uint _778 = validCount;
            validCount = _778 + uint(1);
            precise float _784 = sectorHeights[i_2] + particleRadius;
            valid[_778] = _784;
        }
    }
    for (uint i_3 = 1u; i_3 < validCount; i_3++)
    {
        float item = valid[i_3];
        uint j = i_3;
        for (;;)
        {
            bool _809 = j > 0u;
            bool _818;
            if (_809)
            {
                _818 = valid[j - 1u] > item;
            }
            else
            {
                _818 = _809;
            }
            if (_818)
            {
                valid[j] = valid[j - 1u];
                j--;
                continue;
            }
            else
            {
                break;
            }
        }
        valid[j] = item;
    }
    float surface = asfloat(params.Load(44));
    bool hasSurface = validCount >= 4u;
    if (hasSurface)
    {
        precise float _848 = initialSurface + 0.20000000298023223876953125f;
        surface = clamp(valid[validCount / 2u], particleRadius, _848);
    }
    float3 waterVelocity = 0.0f.xxx;
    float velocityWeight = 0.0f;
    precise float _857 = 2.0f * spacing;
    precise float _858 = radius + _857;
    float velocityReach = _858;
    precise float _862 = velocityReach * velocityReach;
    float velocityReach2 = _862;
    Particle p_1;
    for (uint i_4 = 0u; i_4 < count; i_4++)
    {
        Particle _875;
        _875.px = asfloat(_679.Load(i_4 * 28 + 0));
        _875.py = asfloat(_679.Load(i_4 * 28 + 4));
        _875.pz = asfloat(_679.Load(i_4 * 28 + 8));
        _875.vx = asfloat(_679.Load(i_4 * 28 + 12));
        _875.vy = asfloat(_679.Load(i_4 * 28 + 16));
        _875.vz = asfloat(_679.Load(i_4 * 28 + 20));
        _875.massKg = asfloat(_679.Load(i_4 * 28 + 24));
        p_1.px = _875.px;
        p_1.py = _875.py;
        p_1.pz = _875.pz;
        p_1.vx = _875.vx;
        p_1.vy = _875.vy;
        p_1.vz = _875.vz;
        p_1.massKg = _875.massKg;
        precise float3 _899 = float3(p_1.px, p_1.py, p_1.pz) - center;
        float3 d_1 = _899;
        float3 param_3 = d_1;
        float d2_1 = squaredLength(param_3);
        if (d2_1 > velocityReach2)
        {
            continue;
        }
        precise float _916 = 0.5f * velocityReach2;
        float param_4 = -d2_1;
        float param_5 = _916;
        precise float _921 = p_1.massKg * exp(fluidDivide(param_4, param_5));
        float w = _921;
        precise float3 _930 = float3(p_1.vx, p_1.vy, p_1.vz) * w;
        precise float3 _932 = waterVelocity + _930;
        waterVelocity = _932;
        precise float _935 = velocityWeight + w;
        velocityWeight = _935;
    }
    if (velocityWeight > 9.9999999392252902907785028219223e-09f)
    {
        float param_6 = 1.0f;
        float param_7 = velocityWeight;
        precise float3 _948 = waterVelocity * fluidDivide(param_6, param_7);
        waterVelocity = _948;
    }
    float submerged = 0.0f;
    if (hasSurface)
    {
        precise float _958 = center.y - radius;
        precise float _959 = surface - _958;
        precise float _961 = 2.0f * radius;
        float cap = clamp(_959, 0.0f, _961);
        precise float _966 = 4.18879032135009765625f * radius;
        precise float _968 = _966 * radius;
        precise float _970 = _968 * radius;
        float volume = _970;
        precise float _973 = 3.1415927410125732421875f * cap;
        precise float _975 = _973 * cap;
        float param_8 = cap;
        float param_9 = 3.0f;
        precise float _982 = radius - fluidDivide(param_8, param_9);
        precise float _983 = _975 * _982;
        float param_10 = _983;
        float param_11 = volume;
        submerged = fluidDivide(param_10, param_11);
    }
    precise float _990 = 4.18879032135009765625f * radius;
    precise float _992 = _990 * radius;
    precise float _994 = _992 * radius;
    float volume_1 = _994;
    float _997;
    if (hasSurface)
    {
        precise float _1002 = density * volume_1;
        precise float _1004 = _1002 * submerged;
        float3 param_12 = gravity;
        float param_13 = squaredLength(param_12);
        precise float _1010 = _1004 * fluidSqrt(param_13);
        precise float _1012 = _1010 * dt;
        _997 = _1012;
    }
    else
    {
        _997 = 0.0f;
    }
    float upward = _997;
    float _1017;
    if (hasSurface)
    {
        precise float _1023 = asfloat(params.Load(12)) * dt;
        precise float _1025 = _1023 * submerged;
        float param_14 = _1025;
        _1017 = oneMinusExpNeg(param_14);
    }
    else
    {
        _1017 = 0.0f;
    }
    float drag = _1017;
    precise float3 _1035 = waterVelocity - velocity;
    precise float _1038 = mass * drag;
    precise float3 _1039 = _1035 * _1038;
    precise float3 _1040 = float3(0.0f, upward, 0.0f) + _1039;
    float3 bodyImpulse = _1040;
    float param_15 = bodyImpulse.x;
    float param_16 = bodyImpulse.y;
    float param_17 = bodyImpulse.z;
    bodyImpulse = float3(quantizeCouplingImpulse(param_15), quantizeCouplingImpulse(param_16), quantizeCouplingImpulse(param_17));
    precise float _1057 = 2.5f * spacing;
    precise float _1058 = radius + _1057;
    float reach = _1058;
    precise float _1062 = reach * reach;
    float reach2 = _1062;
    float3 reactionCenter = asfloat(params.Load4(80)).xyz;
    float previousSurface = asfloat(params.Load(44));
    float param_18 = reach2;
    uint reachKey = couplingDistanceKey(param_18);
    uint bestDistanceKey[64];
    uint bestIndex[64];
    for (uint i_5 = 0u; i_5 < 64u; i_5++)
    {
        bestDistanceKey[i_5] = 4294967295u;
        bestIndex[i_5] = 4294967295u;
    }
    Particle p_2;
    for (uint i_6 = 0u; i_6 < count; i_6++)
    {
        Particle _1106;
        _1106.px = asfloat(_679.Load(i_6 * 28 + 0));
        _1106.py = asfloat(_679.Load(i_6 * 28 + 4));
        _1106.pz = asfloat(_679.Load(i_6 * 28 + 8));
        _1106.vx = asfloat(_679.Load(i_6 * 28 + 12));
        _1106.vy = asfloat(_679.Load(i_6 * 28 + 16));
        _1106.vz = asfloat(_679.Load(i_6 * 28 + 20));
        _1106.massKg = asfloat(_679.Load(i_6 * 28 + 24));
        p_2.px = _1106.px;
        p_2.py = _1106.py;
        p_2.pz = _1106.pz;
        p_2.vx = _1106.vx;
        p_2.vy = _1106.vy;
        p_2.vz = _1106.vz;
        p_2.massKg = _1106.massKg;
        precise float3 _1130 = float3(p_2.px, p_2.py, p_2.pz) - reactionCenter;
        float3 d_2 = _1130;
        float3 param_19 = d_2;
        float d2_2 = squaredLength(param_19);
        float param_20 = d2_2;
        uint distanceKey = couplingDistanceKey(param_20);
        bool _1141 = distanceKey > reachKey;
        bool _1151;
        if (!_1141)
        {
            _1151 = p_2.py > (previousSurface + particleRadius);
        }
        else
        {
            _1151 = _1141;
        }
        if (_1151)
        {
            continue;
        }
        uint insertion = 64u;
        for (uint j_1 = 0u; j_1 < 64u; j_1++)
        {
            bool _1168 = distanceKey < bestDistanceKey[j_1];
            bool _1185;
            if (!_1168)
            {
                bool _1176 = distanceKey == bestDistanceKey[j_1];
                bool _1184;
                if (_1176)
                {
                    _1184 = i_6 < bestIndex[j_1];
                }
                else
                {
                    _1184 = _1176;
                }
                _1185 = _1184;
            }
            else
            {
                _1185 = _1168;
            }
            if (_1185)
            {
                insertion = j_1;
                break;
            }
        }
        if (insertion < 64u)
        {
            for (uint j_2 = 63u; j_2 > insertion; j_2--)
            {
                bestDistanceKey[j_2] = bestDistanceKey[j_2 - 1u];
                bestIndex[j_2] = bestIndex[j_2 - 1u];
            }
            bestDistanceKey[insertion] = distanceKey;
            bestIndex[insertion] = i_6;
        }
    }
    float weightSum = 0.0f;
    uint participants = 0u;
    float weights[64];
    uint i_7 = 0u;
    for (;;)
    {
        bool _1237 = i_7 < 64u;
        bool _1244;
        if (_1237)
        {
            _1244 = bestIndex[i_7] != 4294967295u;
        }
        else
        {
            _1244 = _1237;
        }
        if (_1244)
        {
            precise float _1251 = float(bestDistanceKey[i_7]) * 9.5367431640625e-07f;
            float distanceSquared = _1251;
            float param_21 = distanceSquared;
            float param_22 = fluidSqrt(param_21);
            float param_23 = reach;
            precise float _1266 = 1.0f - fluidDivide(param_22, param_23);
            precise float _1268 = asfloat(_679.Load(bestIndex[i_7] * 28 + 24)) * max(0.0199999995529651641845703125f, _1266);
            float w_1 = _1268;
            weights[i_7] = w_1;
            precise float _1277 = weightSum + w_1;
            weightSum = _1277;
            participants = i_7 + 1u;
            i_7++;
            continue;
        }
        else
        {
            break;
        }
    }
    if ((participants == 0u) || (weightSum <= 9.9999999392252902907785028219223e-09f))
    {
        bodyImpulse = 0.0f.xxx;
    }
    for (uint i_8 = 0u; i_8 < count; i_8++)
    {
        Particle _1305;
        _1305.px = asfloat(_679.Load(i_8 * 28 + 0));
        _1305.py = asfloat(_679.Load(i_8 * 28 + 4));
        _1305.pz = asfloat(_679.Load(i_8 * 28 + 8));
        _1305.vx = asfloat(_679.Load(i_8 * 28 + 12));
        _1305.vy = asfloat(_679.Load(i_8 * 28 + 16));
        _1305.vz = asfloat(_679.Load(i_8 * 28 + 20));
        _1305.massKg = asfloat(_679.Load(i_8 * 28 + 24));
        _1301.Store(i_8 * 28 + 0, asuint(_1305.px));
        _1301.Store(i_8 * 28 + 4, asuint(_1305.py));
        _1301.Store(i_8 * 28 + 8, asuint(_1305.pz));
        _1301.Store(i_8 * 28 + 12, asuint(_1305.vx));
        _1301.Store(i_8 * 28 + 16, asuint(_1305.vy));
        _1301.Store(i_8 * 28 + 20, asuint(_1305.vz));
        _1301.Store(i_8 * 28 + 24, asuint(_1305.massKg));
    }
    float3 reaction = 0.0f.xxx;
    if (weightSum > 9.9999999392252902907785028219223e-09f)
    {
        Particle p_3;
        for (uint i_9 = 0u; i_9 < participants; i_9++)
        {
            uint index = bestIndex[i_9];
            float param_24 = -weights[i_9];
            float param_25 = weightSum;
            float impulseScale = fluidDivide(param_24, param_25);
            precise float3 _1339 = bodyImpulse * impulseScale;
            float3 impulse = _1339;
            Particle _1343;
            _1343.px = asfloat(_1301.Load(index * 28 + 0));
            _1343.py = asfloat(_1301.Load(index * 28 + 4));
            _1343.pz = asfloat(_1301.Load(index * 28 + 8));
            _1343.vx = asfloat(_1301.Load(index * 28 + 12));
            _1343.vy = asfloat(_1301.Load(index * 28 + 16));
            _1343.vz = asfloat(_1301.Load(index * 28 + 20));
            _1343.massKg = asfloat(_1301.Load(index * 28 + 24));
            p_3.px = _1343.px;
            p_3.py = _1343.py;
            p_3.pz = _1343.pz;
            p_3.vx = _1343.vx;
            p_3.vy = _1343.vy;
            p_3.vz = _1343.vz;
            p_3.massKg = _1343.massKg;
            float param_26 = 1.0f;
            float param_27 = p_3.massKg;
            precise float3 _1365 = impulse * fluidDivide(param_26, param_27);
            float3 deltaVelocity = _1365;
            float param_28 = deltaVelocity.x;
            float param_29 = deltaVelocity.y;
            float param_30 = deltaVelocity.z;
            deltaVelocity = float3(quantizeCouplingDeltaVelocity(param_28), quantizeCouplingDeltaVelocity(param_29), quantizeCouplingDeltaVelocity(param_30));
            p_3.vx += deltaVelocity.x;
            p_3.vy += deltaVelocity.y;
            p_3.vz += deltaVelocity.z;
            _1301.Store(index * 28 + 0, asuint(p_3.px));
            _1301.Store(index * 28 + 4, asuint(p_3.py));
            _1301.Store(index * 28 + 8, asuint(p_3.pz));
            _1301.Store(index * 28 + 12, asuint(p_3.vx));
            _1301.Store(index * 28 + 16, asuint(p_3.vy));
            _1301.Store(index * 28 + 20, asuint(p_3.vz));
            _1301.Store(index * 28 + 24, asuint(p_3.massKg));
            precise float3 _1417 = deltaVelocity * p_3.massKg;
            precise float3 _1419 = reaction + _1417;
            reaction = _1419;
        }
    }
    precise float3 _1428 = reaction * (-1.0f);
    precise float3 _1429 = asfloat(params.Load4(96)).xyz + _1428;
    float3 totalBodyImpulse = _1429;
    float param_31 = 1.0f;
    float param_32 = mass;
    precise float3 _1437 = totalBodyImpulse * fluidDivide(param_31, param_32);
    precise float3 _1438 = velocity + _1437;
    float3 bodyVelocity = _1438;
    float param_33 = bodyVelocity.x;
    float param_34 = bodyVelocity.y;
    float param_35 = bodyVelocity.z;
    bodyVelocity = float3(quantizeCouplingDeltaVelocity(param_33), quantizeCouplingDeltaVelocity(param_34), quantizeCouplingDeltaVelocity(param_35));
    precise float3 _1454 = bodyVelocity - velocity;
    precise float3 _1456 = _1454 * mass;
    totalBodyImpulse = _1456;
    _1460.Store(0, asuint(center.x));
    _1460.Store(4, asuint(center.y));
    _1460.Store(8, asuint(center.z));
    _1460.Store(12, asuint(bodyVelocity.x));
    _1460.Store(16, asuint(bodyVelocity.y));
    _1460.Store(20, asuint(bodyVelocity.z));
    float param_36 = 1.0f;
    float param_37 = dt;
    _1460.Store(24, asuint(totalBodyImpulse.x * fluidDivide(param_36, param_37)));
    float param_38 = 1.0f;
    float param_39 = dt;
    _1460.Store(28, asuint(totalBodyImpulse.y * fluidDivide(param_38, param_39)));
    float param_40 = 1.0f;
    float param_41 = dt;
    _1460.Store(32, asuint(totalBodyImpulse.z * fluidDivide(param_40, param_41)));
    precise float3 _1509 = reaction - asfloat(params.Load4(96)).xyz;
    float3 totalWaterReaction = _1509;
    _1460.Store(36, asuint(totalWaterReaction.x));
    _1460.Store(40, asuint(totalWaterReaction.y));
    _1460.Store(44, asuint(totalWaterReaction.z));
    _1460.Store(48, asuint(radius));
    _1460.Store(52, asuint(mass));
    _1460.Store(56, asuint(center.y - radius));
    _1460.Store(60, asuint(surface));
    _1460.Store(64, asuint(submerged));
    _1460.Store(68, asuint(0.0f));
    _1460.Store(72, asuint(0.0f));
    _1460.Store(76, asuint(0.0f));
}

[numthreads(1, 1, 1)]
void main()
{
    comp_main();
}
