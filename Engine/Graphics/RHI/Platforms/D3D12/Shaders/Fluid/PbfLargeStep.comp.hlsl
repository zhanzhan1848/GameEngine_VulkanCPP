struct Sphere
{
    float4 centerRadius;
    float4 velocityDynamic;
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

RWByteAddressBuffer _445 : register(u5, space0);
RWByteAddressBuffer _454 : register(u6, space0);
cbuffer ParameterBuffer : register(b1, space0)
{
    float4 params_boundsMinimum : packoffset(c0);
    float4 params_boundsMaximum : packoffset(c1);
    float4 params_gravityAndRestDensity : packoffset(c2);
    float4 params_fluid : packoffset(c3);
    float4 params_counts : packoffset(c4);
    uint4 params_gridDimensions : packoffset(c5);
    uint4 params_dispatchControl : packoffset(c6);
};

ByteAddressBuffer _667 : register(t2, space0);
RWByteAddressBuffer _974 : register(u3, space0);
RWByteAddressBuffer _999 : register(u4, space0);
ByteAddressBuffer _1093 : register(t0, space0);
RWByteAddressBuffer _1474 : register(u7, space0);
RWByteAddressBuffer _2045 : register(u8, space0);

static uint3 gl_GlobalInvocationID;
struct SPIRV_Cross_Input
{
    uint3 gl_GlobalInvocationID : SV_DispatchThreadID;
};

uint cellIndex(float3 position)
{
    float3 local = clamp((position - params_boundsMinimum.xyz) / params_fluid.x.xxx, 0.0f.xxx, float3(params_gridDimensions.xyz) - 1.0f.xxx);
    uint3 cell = uint3(floor(local));
    return (((cell.y * params_gridDimensions.z) + cell.z) * params_gridDimensions.x) + cell.x;
}

float4 predicted(uint index, uint bufferIndex)
{
    float4 _439;
    if (bufferIndex == 0u)
    {
        _439 = asfloat(_445.Load4(index * 16 + 0));
    }
    else
    {
        _439 = asfloat(_454.Load4(index * 16 + 0));
    }
    return _439;
}

void sortCell(uint cell, uint particleCount)
{
    uint current = _974.Load(cell * 4 + 0);
    uint sortedHead = 4294967295u;
    uint guardCount = 0u;
    for (;;)
    {
        bool _987 = current != 4294967295u;
        bool _994;
        if (_987)
        {
            uint _990 = guardCount;
            guardCount = _990 + uint(1);
            _994 = _990 < particleCount;
        }
        else
        {
            _994 = _987;
        }
        if (_994)
        {
            uint next = _999.Load(current * 4 + 0);
            if ((sortedHead == 4294967295u) || (current < sortedHead))
            {
                _999.Store(current * 4 + 0, sortedHead);
                sortedHead = current;
            }
            else
            {
                uint previous = sortedHead;
                uint following = _999.Load(previous * 4 + 0);
                while ((following != 4294967295u) && (following < current))
                {
                    previous = following;
                    following = _999.Load(previous * 4 + 0);
                }
                _999.Store(current * 4 + 0, following);
                _999.Store(previous * 4 + 0, current);
            }
            current = next;
            continue;
        }
        else
        {
            break;
        }
    }
    _974.Store(cell * 4 + 0, sortedHead);
}

float poly6(float distanceSquared, float radius)
{
    precise float _475 = radius * radius;
    float radiusSquared = _475;
    if (distanceSquared >= radiusSquared)
    {
        return 0.0f;
    }
    precise float _486 = radiusSquared - distanceSquared;
    float term = _486;
    precise float _497 = params_boundsMinimum.w * term;
    precise float _499 = _497 * term;
    precise float _501 = _499 * term;
    float value = _501;
    return value;
}

int3 particleCell(float3 position)
{
    return int3(clamp(floor((position - params_boundsMinimum.xyz) / params_fluid.x.xxx), 0.0f.xxx, float3(params_gridDimensions.xyz) - 1.0f.xxx));
}

uint flattenCell(int3 cell)
{
    return (((uint(cell.y) * params_gridDimensions.z) + uint(cell.z)) * params_gridDimensions.x) + uint(cell.x);
}

float dotStable(float3 a, float3 b)
{
    precise float _385 = a.x * b.x;
    float x = _385;
    precise float _391 = a.y * b.y;
    float y = _391;
    precise float _397 = a.z * b.z;
    float z = _397;
    precise float _401 = x + y;
    float xy = _401;
    precise float _404 = xy + z;
    return _404;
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
        bool _309 = twiceResidual > int(denominator);
        bool _323;
        if (!_309)
        {
            bool _316 = twiceResidual == int(denominator);
            bool _322;
            if (_316)
            {
                _322 = (quotient & 1u) != 0u;
            }
            else
            {
                _322 = _316;
            }
            _323 = _322;
        }
        else
        {
            _323 = _309;
        }
        if (_323)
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
        bool _340 = twiceResidual < (-int(denominator));
        bool _355;
        if (!_340)
        {
            bool _348 = twiceResidual == (-int(denominator));
            bool _354;
            if (_348)
            {
                _354 = (quotient & 1u) != 0u;
            }
            else
            {
                _354 = _348;
            }
            _355 = _354;
        }
        else
        {
            _355 = _340;
        }
        if (_355)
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

float3 spikyGradient(float3 difference, float _distance, float radius)
{
    if ((_distance <= 9.9999999747524270787835121154785e-07f) || (_distance >= radius))
    {
        return 0.0f.xxx;
    }
    precise float _519 = radius - _distance;
    float delta = _519;
    precise float _524 = params_boundsMaximum.w * delta;
    precise float _526 = _524 * delta;
    float param = _526;
    float param_1 = _distance;
    float scale = fluidDivide(param, param_1);
    precise float3 _534 = difference * scale;
    float3 result = _534;
    return result;
}

float lengthStable(float3 value)
{
    float3 param = value;
    float3 param_1 = value;
    float param_2 = dotStable(param, param_1);
    return fluidSqrt(param_2);
}

float3 safeNormal(float3 value, float magnitude)
{
    float3 _541;
    if (magnitude > 9.9999999392252902907785028219223e-09f)
    {
        float param = 1.0f;
        float param_1 = magnitude;
        _541 = value * fluidDivide(param, param_1);
    }
    else
    {
        _541 = float3(0.0f, 1.0f, 0.0f);
    }
    return _541;
}

float lengthStable2(float2 value)
{
    precise float _421 = value.x * value.x;
    float x = _421;
    precise float _427 = value.y * value.y;
    float z = _427;
    precise float _431 = x + z;
    float sum = _431;
    float param = sum;
    return fluidSqrt(param);
}

bool positionFeasible(float3 position, float radius, uint obstacleCount)
{
    for (uint axis = 0u; axis < 3u; axis++)
    {
        bool _632 = position[axis] < ((params_boundsMinimum[axis] + radius) - 9.9999997473787516355514526367188e-06f);
        bool _646;
        if (!_632)
        {
            _646 = position[axis] > ((params_boundsMaximum[axis] - radius) + 9.9999997473787516355514526367188e-06f);
        }
        else
        {
            _646 = _632;
        }
        if (_646)
        {
            return false;
        }
    }
    for (uint j = 0u; j < obstacleCount; j++)
    {
        float4 sphere = asfloat(_667.Load4(j * 32 + 0));
        float3 param = position - sphere.xyz;
        if (lengthStable(param) < ((sphere.w + radius) - 9.9999997473787516355514526367188e-06f))
        {
            return false;
        }
    }
    return true;
}

bool projectPositionConstraints(inout float3 position, float radius, uint obstacleCount)
{
    float _848;
    float2 _860;
    for (uint iteration = 0u; iteration < 64u; iteration++)
    {
        float3 before = position;
        precise float3 _708 = params_boundsMinimum.xyz + radius.xxx;
        precise float3 _714 = params_boundsMaximum.xyz - radius.xxx;
        position = clamp(position, _708, _714);
        for (uint j = 0u; j < obstacleCount; j++)
        {
            float4 sphere = asfloat(_667.Load4(j * 32 + 0));
            precise float3 _733 = position - sphere.xyz;
            float3 offset = _733;
            float3 param = offset;
            float _distance = lengthStable(param);
            precise float _742 = sphere.w + radius;
            float minimumDistance = _742;
            if (_distance < minimumDistance)
            {
                float3 param_1 = offset;
                float param_2 = _distance;
                float3 normal = safeNormal(param_1, param_2);
                precise float3 _757 = normal * minimumDistance;
                float3 projectedOffset = _757;
                precise float3 _761 = sphere.xyz + projectedOffset;
                position = _761;
            }
        }
        precise float _768 = params_boundsMinimum.y + radius;
        float floorY = _768;
        if (position.y <= (floorY + 9.9999997473787516355514526367188e-05f))
        {
            position.y = max(position.y, floorY);
            for (uint j_1 = 0u; j_1 < obstacleCount; j_1++)
            {
                float4 sphere_1 = asfloat(_667.Load4(j_1 * 32 + 0));
                precise float _799 = sphere_1.w + radius;
                float separation = _799;
                precise float _804 = floorY - sphere_1.y;
                float centerToFloor = _804;
                bool _806 = centerToFloor >= 0.0f;
                bool _814;
                if (!_806)
                {
                    _814 = centerToFloor <= (-separation);
                }
                else
                {
                    _814 = _806;
                }
                if (_814)
                {
                    continue;
                }
                precise float _821 = separation * separation;
                precise float _824 = centerToFloor * centerToFloor;
                precise float _825 = _821 - _824;
                float param_3 = max(0.0f, _825);
                float minimumHorizontal = fluidSqrt(param_3);
                precise float2 _834 = position.xz - sphere_1.xz;
                float2 horizontalOffset = _834;
                float2 param_4 = horizontalOffset;
                float horizontal = lengthStable2(param_4);
                if (horizontal >= minimumHorizontal)
                {
                    continue;
                }
                if (horizontal > 9.9999999392252902907785028219223e-09f)
                {
                    float param_5 = 1.0f;
                    float param_6 = horizontal;
                    _848 = fluidDivide(param_5, param_6);
                }
                else
                {
                    _848 = 0.0f;
                }
                float inverseHorizontal = _848;
                if (horizontal > 9.9999999392252902907785028219223e-09f)
                {
                    precise float2 _865 = horizontalOffset * inverseHorizontal;
                    _860 = _865;
                }
                else
                {
                    _860 = float2(1.0f, 0.0f);
                }
                float2 direction = _860;
                precise float2 _872 = direction * minimumHorizontal;
                float2 projectedOffset_1 = _872;
                precise float2 _876 = sphere_1.xz + projectedOffset_1;
                position.x = _876.x;
                position.z = _876.y;
            }
        }
        bool _886 = any(isnan(position));
        bool _893;
        if (!_886)
        {
            _893 = any(isinf(position));
        }
        else
        {
            _893 = _886;
        }
        if (_893)
        {
            return false;
        }
        float3 param_7 = position;
        float param_8 = radius;
        uint param_9 = obstacleCount;
        if (positionFeasible(param_7, param_8, param_9))
        {
            return true;
        }
        float3 motion = position - before;
        float3 param_10 = motion;
        float3 param_11 = motion;
        if (dotStable(param_10, param_11) <= 9.9999998245167004418121337039338e-15f)
        {
            break;
        }
    }
    float3 param_12 = position;
    float param_13 = radius;
    uint param_14 = obstacleCount;
    return positionFeasible(param_12, param_13, param_14);
}

float3 quantizePosition(float3 value)
{
    return (sign(value) * floor((abs(value) / 1.52587890625e-05f.xxx) + 0.5f.xxx)) * 1.52587890625e-05f;
}

void storePredicted(uint index, uint bufferIndex, float4 value)
{
    if (bufferIndex == 0u)
    {
        _445.Store4(index * 16 + 0, asuint(value));
    }
    else
    {
        _454.Store4(index * 16 + 0, asuint(value));
    }
}

void comp_main()
{
    uint i = gl_GlobalInvocationID.x;
    uint particleCount = uint(params_counts.x);
    uint cellCount = params_gridDimensions.w;
    if (params_dispatchControl.x == 0u)
    {
        if (i < cellCount)
        {
            _974.Store(i * 4 + 0, 4294967295u);
        }
        return;
    }
    if (params_dispatchControl.x == 1u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle _1097;
        _1097.px = asfloat(_1093.Load(i * 28 + 0));
        _1097.py = asfloat(_1093.Load(i * 28 + 4));
        _1097.pz = asfloat(_1093.Load(i * 28 + 8));
        _1097.vx = asfloat(_1093.Load(i * 28 + 12));
        _1097.vy = asfloat(_1093.Load(i * 28 + 16));
        _1097.vz = asfloat(_1093.Load(i * 28 + 20));
        _1097.massKg = asfloat(_1093.Load(i * 28 + 24));
        Particle p;
        p.px = _1097.px;
        p.py = _1097.py;
        p.pz = _1097.pz;
        p.vx = _1097.vx;
        p.vy = _1097.vy;
        p.vz = _1097.vz;
        p.massKg = _1097.massKg;
        precise float _1117 = params_fluid.z * params_fluid.z;
        float dtSquared = _1117;
        precise float3 _1128 = float3(p.vx, p.vy, p.vz) * params_fluid.z;
        float3 velocityStep = _1128;
        precise float3 _1134 = params_gravityAndRestDensity.xyz * dtSquared;
        float3 gravityStep = _1134;
        precise float3 _1144 = float3(p.px, p.py, p.pz) + velocityStep;
        precise float3 _1146 = _1144 + gravityStep;
        float3 position = _1146;
        _445.Store4(i * 16 + 0, asuint(float4(position, p.massKg)));
        float3 param = position;
        uint cell = cellIndex(param);
        uint _1164;
        _974.InterlockedExchange(cell * 4 + 0, i, _1164);
        _999.Store(i * 4 + 0, _1164);
        return;
    }
    if (params_dispatchControl.x == 2u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_1 = i;
        uint param_2 = params_dispatchControl.y;
        float3 position_1 = predicted(param_1, param_2).xyz;
        float3 param_3 = position_1;
        uint cell_1 = cellIndex(param_3);
        uint _1194;
        _974.InterlockedExchange(cell_1 * 4 + 0, i, _1194);
        _999.Store(i * 4 + 0, _1194);
        return;
    }
    if (params_dispatchControl.x == 6u)
    {
        if (i < cellCount)
        {
            uint param_4 = i;
            uint param_5 = particleCount;
            sortCell(param_4, param_5);
        }
        return;
    }
    if (params_dispatchControl.x == 3u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_6 = i;
        uint param_7 = params_dispatchControl.y;
        float4 state = predicted(param_6, param_7);
        float3 position_2 = state.xyz;
        float h = params_fluid.x;
        float restDensity = params_gravityAndRestDensity.w;
        float param_8 = 0.0f;
        float param_9 = h;
        precise float _1248 = state.w * poly6(param_8, param_9);
        float density = _1248;
        float3 gradientSum = 0.0f.xxx;
        float gradientSquares = 0.0f;
        float3 param_10 = position_2;
        int3 centerCell = particleCell(param_10);
        uint cursorCount = 0u;
        int _1260 = max((centerCell.y - 1), 0);
        uint cursors[27];
        for (int cy = _1260; cy <= min((centerCell.y + 1), (int(params_gridDimensions.y) - 1)); cy++)
        {
            int _1280 = max((centerCell.z - 1), 0);
            for (int cz = _1280; cz <= min((centerCell.z + 1), (int(params_gridDimensions.z) - 1)); cz++)
            {
                int _1300 = max((centerCell.x - 1), 0);
                for (int cx = _1300; cx <= min((centerCell.x + 1), (int(params_gridDimensions.x) - 1)); cx++)
                {
                    uint _1320 = cursorCount;
                    cursorCount = _1320 + uint(1);
                    int3 param_11 = int3(cx, cy, cz);
                    cursors[_1320] = _974.Load(flattenCell(param_11) * 4 + 0);
                }
            }
        }
        uint guardCount = 0u;
        for (;;)
        {
            uint _1343 = guardCount;
            uint _1344 = _1343 + uint(1);
            guardCount = _1344;
            uint _1347 = uint(params_counts.x);
            if (_1343 < _1347)
            {
                uint j = 4294967295u;
                uint selected = 27u;
                for (uint slot = 0u; slot < cursorCount; slot++)
                {
                    if (cursors[slot] < j)
                    {
                        j = cursors[slot];
                        selected = slot;
                    }
                }
                if (selected == 27u)
                {
                    break;
                }
                cursors[selected] = _999.Load(j * 4 + 0);
                if (j != i)
                {
                    uint param_12 = j;
                    uint param_13 = params_dispatchControl.y;
                    float4 other = predicted(param_12, param_13);
                    precise float3 _1399 = position_2 - other.xyz;
                    float3 difference = _1399;
                    float3 param_14 = difference;
                    float3 param_15 = difference;
                    float distanceSquared = dotStable(param_14, param_15);
                    if (distanceSquared < (h * h))
                    {
                        float param_16 = distanceSquared;
                        float _distance = fluidSqrt(param_16);
                        float param_17 = distanceSquared;
                        float param_18 = h;
                        precise float _1424 = other.w * poly6(param_17, param_18);
                        precise float _1426 = density + _1424;
                        density = _1426;
                        float3 param_19 = difference;
                        float param_20 = _distance;
                        float param_21 = h;
                        float param_22 = other.w;
                        float param_23 = restDensity;
                        precise float3 _1441 = spikyGradient(param_19, param_20, param_21) * fluidDivide(param_22, param_23);
                        float3 gradient = _1441;
                        precise float3 _1444 = gradientSum + gradient;
                        gradientSum = _1444;
                        float3 param_24 = gradient;
                        float3 param_25 = gradient;
                        precise float _1451 = gradientSquares + dotStable(param_24, param_25);
                        gradientSquares = _1451;
                    }
                }
                continue;
            }
            else
            {
                break;
            }
        }
        float param_26 = density;
        float param_27 = restDensity;
        precise float _1459 = fluidDivide(param_26, param_27) - 1.019999980926513671875f;
        float constraint = _1459;
        float3 param_28 = gradientSum;
        float3 param_29 = gradientSum;
        float gradientSumSquares = dotStable(param_28, param_29);
        precise float _1469 = gradientSquares + gradientSumSquares;
        precise float _1470 = _1469 + 9.9999999747524270787835121154785e-07f;
        float denominator = _1470;
        float param_30 = -max(0.0f, constraint);
        float param_31 = denominator;
        _1474.Store(i * 4 + 0, asuint(fluidDivide(param_30, param_31)));
        return;
    }
    if (params_dispatchControl.x == 4u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_32 = i;
        uint param_33 = params_dispatchControl.y;
        float4 state_1 = predicted(param_32, param_33);
        float3 position_3 = state_1.xyz;
        float h_1 = params_fluid.x;
        float restDensity_1 = params_gravityAndRestDensity.w;
        precise float _1516 = 0.300000011920928955078125f * h_1;
        precise float _1518 = 0.300000011920928955078125f * h_1;
        precise float _1519 = _1516 * _1518;
        float param_34 = _1519;
        float param_35 = h_1;
        float reference = max(poly6(param_34, param_35), 9.9999999747524270787835121154785e-07f);
        float3 delta = 0.0f.xxx;
        float3 param_36 = position_3;
        int3 centerCell_1 = particleCell(param_36);
        uint cursorCount_1 = 0u;
        int _1535 = max((centerCell_1.y - 1), 0);
        uint cursors_1[27];
        for (int cy_1 = _1535; cy_1 <= min((centerCell_1.y + 1), (int(params_gridDimensions.y) - 1)); cy_1++)
        {
            int _1555 = max((centerCell_1.z - 1), 0);
            for (int cz_1 = _1555; cz_1 <= min((centerCell_1.z + 1), (int(params_gridDimensions.z) - 1)); cz_1++)
            {
                int _1575 = max((centerCell_1.x - 1), 0);
                for (int cx_1 = _1575; cx_1 <= min((centerCell_1.x + 1), (int(params_gridDimensions.x) - 1)); cx_1++)
                {
                    uint _1592 = cursorCount_1;
                    cursorCount_1 = _1592 + uint(1);
                    int3 param_37 = int3(cx_1, cy_1, cz_1);
                    cursors_1[_1592] = _974.Load(flattenCell(param_37) * 4 + 0);
                }
            }
        }
        uint guardCount_1 = 0u;
        for (;;)
        {
            uint _1615 = guardCount_1;
            uint _1616 = _1615 + uint(1);
            guardCount_1 = _1616;
            uint _1619 = uint(params_counts.x);
            if (_1615 < _1619)
            {
                uint j_1 = 4294967295u;
                uint selected_1 = 27u;
                for (uint slot_1 = 0u; slot_1 < cursorCount_1; slot_1++)
                {
                    if (cursors_1[slot_1] < j_1)
                    {
                        j_1 = cursors_1[slot_1];
                        selected_1 = slot_1;
                    }
                }
                if (selected_1 == 27u)
                {
                    break;
                }
                cursors_1[selected_1] = _999.Load(j_1 * 4 + 0);
                if (j_1 != i)
                {
                    uint param_38 = j_1;
                    uint param_39 = params_dispatchControl.y;
                    float4 other_1 = predicted(param_38, param_39);
                    precise float3 _1671 = position_3 - other_1.xyz;
                    float3 difference_1 = _1671;
                    float3 param_40 = difference_1;
                    float3 param_41 = difference_1;
                    float distanceSquared_1 = dotStable(param_40, param_41);
                    if (distanceSquared_1 < (h_1 * h_1))
                    {
                        float param_42 = distanceSquared_1;
                        float _distance_1 = fluidSqrt(param_42);
                        precise float _1692 = _distance_1 * _distance_1;
                        float ratioDistanceSquared = _1692;
                        float param_43 = ratioDistanceSquared;
                        float param_44 = h_1;
                        float param_45 = poly6(param_43, param_44);
                        float param_46 = reference;
                        float ratio = fluidDivide(param_45, param_46);
                        precise float _1706 = ratio * ratio;
                        float ratioSquared = _1706;
                        precise float _1710 = ratioSquared * ratioSquared;
                        float ratioFourth = _1710;
                        precise float _1714 = (-9.9999997473787516355514526367188e-06f) * ratioFourth;
                        float artificialPressure = _1714;
                        precise float _1722 = asfloat(_1474.Load(i * 4 + 0)) + asfloat(_1474.Load(j_1 * 4 + 0));
                        precise float _1724 = _1722 + artificialPressure;
                        float pressure = _1724;
                        precise float _1729 = other_1.w * pressure;
                        float param_47 = _1729;
                        float param_48 = restDensity_1;
                        float correctionScale = fluidDivide(param_47, param_48);
                        float3 param_49 = difference_1;
                        float param_50 = _distance_1;
                        float param_51 = h_1;
                        precise float3 _1743 = spikyGradient(param_49, param_50, param_51) * correctionScale;
                        float3 correction = _1743;
                        precise float3 _1746 = delta + correction;
                        delta = _1746;
                    }
                }
                continue;
            }
            else
            {
                break;
            }
        }
        uint obstacleCount = uint(params_counts.z);
        precise float3 _1753 = position_3 + delta;
        position_3 = _1753;
        float3 param_52 = position_3;
        float param_53 = params_fluid.y;
        uint param_54 = obstacleCount;
        bool _1763 = projectPositionConstraints(param_52, param_53, param_54);
        position_3 = param_52;
        bool valid = _1763;
        float3 param_55 = position_3;
        position_3 = quantizePosition(param_55);
        bool _1780;
        if (valid)
        {
            float3 param_56 = position_3;
            float param_57 = params_fluid.y;
            uint param_58 = obstacleCount;
            bool _1778 = projectPositionConstraints(param_56, param_57, param_58);
            position_3 = param_56;
            _1780 = _1778;
        }
        else
        {
            _1780 = valid;
        }
        valid = _1780;
        if (!valid)
        {
            position_3 = asfloat(2143289344u).xxx;
        }
        uint param_59 = i;
        uint param_60 = 1u - params_dispatchControl.y;
        float4 param_61 = float4(position_3, state_1.w);
        storePredicted(param_59, param_60, param_61);
        return;
    }
    if (params_dispatchControl.x == 5u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle _1819;
        _1819.px = asfloat(_1093.Load(i * 28 + 0));
        _1819.py = asfloat(_1093.Load(i * 28 + 4));
        _1819.pz = asfloat(_1093.Load(i * 28 + 8));
        _1819.vx = asfloat(_1093.Load(i * 28 + 12));
        _1819.vy = asfloat(_1093.Load(i * 28 + 16));
        _1819.vz = asfloat(_1093.Load(i * 28 + 20));
        _1819.massKg = asfloat(_1093.Load(i * 28 + 24));
        Particle original;
        original.px = _1819.px;
        original.py = _1819.py;
        original.pz = _1819.pz;
        original.vx = _1819.vx;
        original.vy = _1819.vy;
        original.vz = _1819.vz;
        original.massKg = _1819.massKg;
        float3 previous = float3(original.px, original.py, original.pz);
        uint param_62 = i;
        uint param_63 = params_dispatchControl.y;
        float3 position_4 = predicted(param_62, param_63).xyz;
        precise float3 _1853 = position_4 - previous;
        float3 displacement = _1853;
        float param_64 = 1.0f;
        float param_65 = params_fluid.z;
        float inverseStep = fluidDivide(param_64, param_65);
        precise float3 _1863 = displacement * inverseStep;
        float3 velocity = _1863;
        float radius = params_fluid.y;
        float damping = params_fluid.w;
        uint obstacleCount_1 = uint(params_counts.z);
        for (uint j_2 = 0u; j_2 < obstacleCount_1; j_2++)
        {
            float4 sphere = asfloat(_667.Load4(j_2 * 32 + 0));
            precise float3 _1891 = position_4 - sphere.xyz;
            float3 d = _1891;
            float3 param_66 = d;
            float _distance_2 = lengthStable(param_66);
            float3 param_67 = d;
            float param_68 = _distance_2;
            float3 normal = safeNormal(param_67, param_68);
            float3 param_69 = velocity;
            float3 param_70 = normal;
            float normalSpeed = dotStable(param_69, param_70);
            if (_distance_2 <= ((sphere.w + radius) + 9.9999997473787516355514526367188e-06f))
            {
                if (asfloat(_667.Load(j_2 * 32 + 28)) > 0.5f)
                {
                    precise float3 _1935 = float3(original.vx, original.vy, original.vz) - asfloat(_667.Load4(j_2 * 32 + 16)).xyz;
                    float3 relativeVelocity = _1935;
                    float3 param_71 = relativeVelocity;
                    float3 param_72 = normal;
                    float incoming = dotStable(param_71, param_72);
                    if (incoming < 0.0f)
                    {
                        precise float _1951 = 1.0f + damping;
                        precise float _1952 = (-original.massKg) * _1951;
                        precise float _1954 = _1952 * incoming;
                        float impulseMagnitude = _1954;
                        precise float3 _1958 = normal * impulseMagnitude;
                        float3 impulse = _1958;
                        float param_73 = 1.0f;
                        float param_74 = original.massKg;
                        float inverseMass = fluidDivide(param_73, param_74);
                        precise float3 _1967 = impulse * inverseMass;
                        precise float3 _1969 = velocity + _1967;
                        velocity = _1969;
                    }
                }
                else
                {
                    if (normalSpeed < 0.0f)
                    {
                        precise float _1977 = 1.0f + damping;
                        precise float _1979 = _1977 * normalSpeed;
                        precise float3 _1980 = normal * _1979;
                        precise float3 _1982 = velocity - _1980;
                        velocity = _1982;
                    }
                }
            }
        }
        for (uint axis = 0u; axis < 3u; axis++)
        {
            bool _2002 = position_4[axis] <= ((params_boundsMinimum[axis] + radius) + 9.9999997473787516355514526367188e-06f);
            bool _2009;
            if (_2002)
            {
                _2009 = velocity[axis] < 0.0f;
            }
            else
            {
                _2009 = _2002;
            }
            bool _2030;
            if (!_2009)
            {
                bool _2022 = position_4[axis] >= ((params_boundsMaximum[axis] - radius) - 9.9999997473787516355514526367188e-06f);
                bool _2029;
                if (_2022)
                {
                    _2029 = velocity[axis] > 0.0f;
                }
                else
                {
                    _2029 = _2022;
                }
                _2030 = _2029;
            }
            else
            {
                _2030 = _2009;
            }
            if (_2030)
            {
                precise float _2038 = velocity[axis] * (-damping);
                velocity[axis] = _2038;
            }
        }
        Particle _2061 = { position_4.x, position_4.y, position_4.z, velocity.x, velocity.y, velocity.z, original.massKg };
        _2045.Store(i * 28 + 0, asuint(_2061.px));
        _2045.Store(i * 28 + 4, asuint(_2061.py));
        _2045.Store(i * 28 + 8, asuint(_2061.pz));
        _2045.Store(i * 28 + 12, asuint(_2061.vx));
        _2045.Store(i * 28 + 16, asuint(_2061.vy));
        _2045.Store(i * 28 + 20, asuint(_2061.vz));
        _2045.Store(i * 28 + 24, asuint(_2061.massKg));
    }
}

[numthreads(64, 1, 1)]
void main(SPIRV_Cross_Input stage_input)
{
    gl_GlobalInvocationID = stage_input.gl_GlobalInvocationID;
    comp_main();
}
