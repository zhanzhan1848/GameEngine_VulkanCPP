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

RWByteAddressBuffer _158 : register(u5, space0);
RWByteAddressBuffer _168 : register(u6, space0);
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

ByteAddressBuffer _379 : register(t2, space0);
RWByteAddressBuffer _684 : register(u3, space0);
RWByteAddressBuffer _710 : register(u4, space0);
ByteAddressBuffer _804 : register(t0, space0);
RWByteAddressBuffer _1181 : register(u7, space0);
RWByteAddressBuffer _1742 : register(u8, space0);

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
    float4 _152;
    if (bufferIndex == 0u)
    {
        _152 = asfloat(_158.Load4(index * 16 + 0));
    }
    else
    {
        _152 = asfloat(_168.Load4(index * 16 + 0));
    }
    return _152;
}

void sortCell(uint cell, uint particleCount)
{
    uint current = _684.Load(cell * 4 + 0);
    uint sortedHead = 4294967295u;
    uint guardCount = 0u;
    for (;;)
    {
        bool _698 = current != 4294967295u;
        bool _705;
        if (_698)
        {
            uint _701 = guardCount;
            guardCount = _701 + uint(1);
            _705 = _701 < particleCount;
        }
        else
        {
            _705 = _698;
        }
        if (_705)
        {
            uint next = _710.Load(current * 4 + 0);
            if ((sortedHead == 4294967295u) || (current < sortedHead))
            {
                _710.Store(current * 4 + 0, sortedHead);
                sortedHead = current;
            }
            else
            {
                uint previous = sortedHead;
                uint following = _710.Load(previous * 4 + 0);
                while ((following != 4294967295u) && (following < current))
                {
                    previous = following;
                    following = _710.Load(previous * 4 + 0);
                }
                _710.Store(current * 4 + 0, following);
                _710.Store(previous * 4 + 0, current);
            }
            current = next;
            continue;
        }
        else
        {
            break;
        }
    }
    _684.Store(cell * 4 + 0, sortedHead);
}

float poly6(float distanceSquared, float radius)
{
    precise float _189 = radius * radius;
    float radiusSquared = _189;
    if (distanceSquared >= radiusSquared)
    {
        return 0.0f;
    }
    precise float _200 = radiusSquared - distanceSquared;
    float term = _200;
    precise float _211 = params_boundsMinimum.w * term;
    precise float _213 = _211 * term;
    precise float _215 = _213 * term;
    float value = _215;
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
    precise float _98 = a.x * b.x;
    float x = _98;
    precise float _105 = a.y * b.y;
    float y = _105;
    precise float _112 = a.z * b.z;
    float z = _112;
    precise float _116 = x + y;
    float xy = _116;
    precise float _119 = xy + z;
    return _119;
}

float3 spikyGradient(float3 difference, float _distance, float radius)
{
    if ((_distance <= 9.9999999747524270787835121154785e-07f) || (_distance >= radius))
    {
        return 0.0f.xxx;
    }
    precise float _233 = radius - _distance;
    float delta = _233;
    precise float _239 = params_boundsMaximum.w * delta;
    precise float _241 = _239 * delta;
    precise float _243 = _241 / _distance;
    float scale = _243;
    precise float3 _247 = difference * scale;
    float3 result = _247;
    return result;
}

float lengthStable(float3 value)
{
    float3 param = value;
    float3 param_1 = value;
    return sqrt(dotStable(param, param_1));
}

float3 safeNormal(float3 value, float magnitude)
{
    float3 _254;
    if (magnitude > 9.9999999392252902907785028219223e-09f)
    {
        _254 = value * (1.0f / magnitude);
    }
    else
    {
        _254 = float3(0.0f, 1.0f, 0.0f);
    }
    return _254;
}

float lengthStable2(float2 value)
{
    precise float _135 = value.x * value.x;
    float x = _135;
    precise float _141 = value.y * value.y;
    float z = _141;
    precise float _145 = x + z;
    float sum = _145;
    return sqrt(sum);
}

bool positionFeasible(float3 position, float radius, uint obstacleCount)
{
    for (uint axis = 0u; axis < 3u; axis++)
    {
        bool _344 = position[axis] < ((params_boundsMinimum[axis] + radius) - 9.9999997473787516355514526367188e-06f);
        bool _358;
        if (!_344)
        {
            _358 = position[axis] > ((params_boundsMaximum[axis] - radius) + 9.9999997473787516355514526367188e-06f);
        }
        else
        {
            _358 = _344;
        }
        if (_358)
        {
            return false;
        }
    }
    for (uint j = 0u; j < obstacleCount; j++)
    {
        float4 sphere = asfloat(_379.Load4(j * 32 + 0));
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
    float _559;
    float2 _569;
    for (uint iteration = 0u; iteration < 64u; iteration++)
    {
        float3 before = position;
        precise float3 _420 = params_boundsMinimum.xyz + radius.xxx;
        precise float3 _426 = params_boundsMaximum.xyz - radius.xxx;
        position = clamp(position, _420, _426);
        for (uint j = 0u; j < obstacleCount; j++)
        {
            float4 sphere = asfloat(_379.Load4(j * 32 + 0));
            precise float3 _445 = position - sphere.xyz;
            float3 offset = _445;
            float3 param = offset;
            float _distance = lengthStable(param);
            precise float _454 = sphere.w + radius;
            float minimumDistance = _454;
            if (_distance < minimumDistance)
            {
                float3 param_1 = offset;
                float param_2 = _distance;
                float3 normal = safeNormal(param_1, param_2);
                precise float3 _469 = normal * minimumDistance;
                float3 projectedOffset = _469;
                precise float3 _473 = sphere.xyz + projectedOffset;
                position = _473;
            }
        }
        precise float _480 = params_boundsMinimum.y + radius;
        float floorY = _480;
        if (position.y <= (floorY + 9.9999997473787516355514526367188e-05f))
        {
            position.y = max(position.y, floorY);
            for (uint j_1 = 0u; j_1 < obstacleCount; j_1++)
            {
                float4 sphere_1 = asfloat(_379.Load4(j_1 * 32 + 0));
                precise float _511 = sphere_1.w + radius;
                float separation = _511;
                precise float _516 = floorY - sphere_1.y;
                float centerToFloor = _516;
                bool _518 = centerToFloor >= 0.0f;
                bool _526;
                if (!_518)
                {
                    _526 = centerToFloor <= (-separation);
                }
                else
                {
                    _526 = _518;
                }
                if (_526)
                {
                    continue;
                }
                precise float _533 = separation * separation;
                precise float _536 = centerToFloor * centerToFloor;
                precise float _537 = _533 - _536;
                float minimumHorizontal = sqrt(max(0.0f, _537));
                precise float2 _545 = position.xz - sphere_1.xz;
                float2 horizontalOffset = _545;
                float2 param_3 = horizontalOffset;
                float horizontal = lengthStable2(param_3);
                if (horizontal >= minimumHorizontal)
                {
                    continue;
                }
                if (horizontal > 9.9999999392252902907785028219223e-09f)
                {
                    precise float _563 = 1.0f / horizontal;
                    _559 = _563;
                }
                else
                {
                    _559 = 0.0f;
                }
                float inverseHorizontal = _559;
                if (horizontal > 9.9999999392252902907785028219223e-09f)
                {
                    precise float2 _574 = horizontalOffset * inverseHorizontal;
                    _569 = _574;
                }
                else
                {
                    _569 = float2(1.0f, 0.0f);
                }
                float2 direction = _569;
                precise float2 _581 = direction * minimumHorizontal;
                float2 projectedOffset_1 = _581;
                precise float2 _585 = sphere_1.xz + projectedOffset_1;
                position.x = _585.x;
                position.z = _585.y;
            }
        }
        bool _595 = any(isnan(position));
        bool _602;
        if (!_595)
        {
            _602 = any(isinf(position));
        }
        else
        {
            _602 = _595;
        }
        if (_602)
        {
            return false;
        }
        float3 param_4 = position;
        float param_5 = radius;
        uint param_6 = obstacleCount;
        if (positionFeasible(param_4, param_5, param_6))
        {
            return true;
        }
        float3 motion = position - before;
        float3 param_7 = motion;
        float3 param_8 = motion;
        if (dotStable(param_7, param_8) <= 9.9999998245167004418121337039338e-15f)
        {
            break;
        }
    }
    float3 param_9 = position;
    float param_10 = radius;
    uint param_11 = obstacleCount;
    return positionFeasible(param_9, param_10, param_11);
}

float3 quantizePosition(float3 value)
{
    return (sign(value) * floor((abs(value) / 1.52587890625e-05f.xxx) + 0.5f.xxx)) * 1.52587890625e-05f;
}

void storePredicted(uint index, uint bufferIndex, float4 value)
{
    if (bufferIndex == 0u)
    {
        _158.Store4(index * 16 + 0, asuint(value));
    }
    else
    {
        _168.Store4(index * 16 + 0, asuint(value));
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
            _684.Store(i * 4 + 0, 4294967295u);
        }
        return;
    }
    if (params_dispatchControl.x == 1u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle _808;
        _808.px = asfloat(_804.Load(i * 28 + 0));
        _808.py = asfloat(_804.Load(i * 28 + 4));
        _808.pz = asfloat(_804.Load(i * 28 + 8));
        _808.vx = asfloat(_804.Load(i * 28 + 12));
        _808.vy = asfloat(_804.Load(i * 28 + 16));
        _808.vz = asfloat(_804.Load(i * 28 + 20));
        _808.massKg = asfloat(_804.Load(i * 28 + 24));
        Particle p;
        p.px = _808.px;
        p.py = _808.py;
        p.pz = _808.pz;
        p.vx = _808.vx;
        p.vy = _808.vy;
        p.vz = _808.vz;
        p.massKg = _808.massKg;
        precise float _829 = params_fluid.z * params_fluid.z;
        float dtSquared = _829;
        precise float3 _840 = float3(p.vx, p.vy, p.vz) * params_fluid.z;
        float3 velocityStep = _840;
        precise float3 _846 = params_gravityAndRestDensity.xyz * dtSquared;
        float3 gravityStep = _846;
        precise float3 _856 = float3(p.px, p.py, p.pz) + velocityStep;
        precise float3 _858 = _856 + gravityStep;
        float3 position = _858;
        _158.Store4(i * 16 + 0, asuint(float4(position, p.massKg)));
        float3 param = position;
        uint cell = cellIndex(param);
        uint _876;
        _684.InterlockedExchange(cell * 4 + 0, i, _876);
        _710.Store(i * 4 + 0, _876);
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
        uint _906;
        _684.InterlockedExchange(cell_1 * 4 + 0, i, _906);
        _710.Store(i * 4 + 0, _906);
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
        precise float _960 = state.w * poly6(param_8, param_9);
        float density = _960;
        float3 gradientSum = 0.0f.xxx;
        float gradientSquares = 0.0f;
        float3 param_10 = position_2;
        int3 centerCell = particleCell(param_10);
        uint cursorCount = 0u;
        int _972 = max((centerCell.y - 1), 0);
        uint cursors[27];
        for (int cy = _972; cy <= min((centerCell.y + 1), (int(params_gridDimensions.y) - 1)); cy++)
        {
            int _992 = max((centerCell.z - 1), 0);
            for (int cz = _992; cz <= min((centerCell.z + 1), (int(params_gridDimensions.z) - 1)); cz++)
            {
                int _1012 = max((centerCell.x - 1), 0);
                for (int cx = _1012; cx <= min((centerCell.x + 1), (int(params_gridDimensions.x) - 1)); cx++)
                {
                    uint _1032 = cursorCount;
                    cursorCount = _1032 + uint(1);
                    int3 param_11 = int3(cx, cy, cz);
                    cursors[_1032] = _684.Load(flattenCell(param_11) * 4 + 0);
                }
            }
        }
        uint guardCount = 0u;
        for (;;)
        {
            uint _1055 = guardCount;
            uint _1056 = _1055 + uint(1);
            guardCount = _1056;
            uint _1059 = uint(params_counts.x);
            if (_1055 < _1059)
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
                cursors[selected] = _710.Load(j * 4 + 0);
                if (j != i)
                {
                    uint param_12 = j;
                    uint param_13 = params_dispatchControl.y;
                    float4 other = predicted(param_12, param_13);
                    precise float3 _1111 = position_2 - other.xyz;
                    float3 difference = _1111;
                    float3 param_14 = difference;
                    float3 param_15 = difference;
                    float distanceSquared = dotStable(param_14, param_15);
                    if (distanceSquared < (h * h))
                    {
                        float _distance = sqrt(distanceSquared);
                        float param_16 = distanceSquared;
                        float param_17 = h;
                        precise float _1135 = other.w * poly6(param_16, param_17);
                        precise float _1137 = density + _1135;
                        density = _1137;
                        float3 param_18 = difference;
                        float param_19 = _distance;
                        float param_20 = h;
                        precise float _1149 = other.w / restDensity;
                        precise float3 _1150 = spikyGradient(param_18, param_19, param_20) * _1149;
                        float3 gradient = _1150;
                        precise float3 _1153 = gradientSum + gradient;
                        gradientSum = _1153;
                        float3 param_21 = gradient;
                        float3 param_22 = gradient;
                        precise float _1160 = gradientSquares + dotStable(param_21, param_22);
                        gradientSquares = _1160;
                    }
                }
                continue;
            }
            else
            {
                break;
            }
        }
        precise float _1164 = density / restDensity;
        precise float _1166 = _1164 - 1.019999980926513671875f;
        float constraint = _1166;
        float3 param_23 = gradientSum;
        float3 param_24 = gradientSum;
        float gradientSumSquares = dotStable(param_23, param_24);
        precise float _1176 = gradientSquares + gradientSumSquares;
        precise float _1177 = _1176 + 9.9999999747524270787835121154785e-07f;
        float denominator = _1177;
        precise float _1187 = (-max(0.0f, constraint)) / denominator;
        _1181.Store(i * 4 + 0, asuint(_1187));
        return;
    }
    if (params_dispatchControl.x == 4u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_25 = i;
        uint param_26 = params_dispatchControl.y;
        float4 state_1 = predicted(param_25, param_26);
        float3 position_3 = state_1.xyz;
        float h_1 = params_fluid.x;
        float restDensity_1 = params_gravityAndRestDensity.w;
        precise float _1222 = 0.300000011920928955078125f * h_1;
        precise float _1224 = 0.300000011920928955078125f * h_1;
        precise float _1225 = _1222 * _1224;
        float param_27 = _1225;
        float param_28 = h_1;
        float reference = max(poly6(param_27, param_28), 9.9999999747524270787835121154785e-07f);
        float3 delta = 0.0f.xxx;
        float3 param_29 = position_3;
        int3 centerCell_1 = particleCell(param_29);
        uint cursorCount_1 = 0u;
        int _1241 = max((centerCell_1.y - 1), 0);
        uint cursors_1[27];
        for (int cy_1 = _1241; cy_1 <= min((centerCell_1.y + 1), (int(params_gridDimensions.y) - 1)); cy_1++)
        {
            int _1261 = max((centerCell_1.z - 1), 0);
            for (int cz_1 = _1261; cz_1 <= min((centerCell_1.z + 1), (int(params_gridDimensions.z) - 1)); cz_1++)
            {
                int _1281 = max((centerCell_1.x - 1), 0);
                for (int cx_1 = _1281; cx_1 <= min((centerCell_1.x + 1), (int(params_gridDimensions.x) - 1)); cx_1++)
                {
                    uint _1298 = cursorCount_1;
                    cursorCount_1 = _1298 + uint(1);
                    int3 param_30 = int3(cx_1, cy_1, cz_1);
                    cursors_1[_1298] = _684.Load(flattenCell(param_30) * 4 + 0);
                }
            }
        }
        uint guardCount_1 = 0u;
        for (;;)
        {
            uint _1321 = guardCount_1;
            uint _1322 = _1321 + uint(1);
            guardCount_1 = _1322;
            uint _1325 = uint(params_counts.x);
            if (_1321 < _1325)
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
                cursors_1[selected_1] = _710.Load(j_1 * 4 + 0);
                if (j_1 != i)
                {
                    uint param_31 = j_1;
                    uint param_32 = params_dispatchControl.y;
                    float4 other_1 = predicted(param_31, param_32);
                    precise float3 _1377 = position_3 - other_1.xyz;
                    float3 difference_1 = _1377;
                    float3 param_33 = difference_1;
                    float3 param_34 = difference_1;
                    float distanceSquared_1 = dotStable(param_33, param_34);
                    if (distanceSquared_1 < (h_1 * h_1))
                    {
                        float _distance_1 = sqrt(distanceSquared_1);
                        precise float _1397 = _distance_1 * _distance_1;
                        float ratioDistanceSquared = _1397;
                        float param_35 = ratioDistanceSquared;
                        float param_36 = h_1;
                        precise float _1405 = poly6(param_35, param_36) / reference;
                        float ratio = _1405;
                        precise float _1409 = ratio * ratio;
                        float ratioSquared = _1409;
                        precise float _1413 = ratioSquared * ratioSquared;
                        float ratioFourth = _1413;
                        precise float _1417 = (-9.9999997473787516355514526367188e-06f) * ratioFourth;
                        float artificialPressure = _1417;
                        precise float _1425 = asfloat(_1181.Load(i * 4 + 0)) + asfloat(_1181.Load(j_1 * 4 + 0));
                        precise float _1427 = _1425 + artificialPressure;
                        float pressure = _1427;
                        precise float _1432 = other_1.w * pressure;
                        precise float _1434 = _1432 / restDensity_1;
                        float correctionScale = _1434;
                        float3 param_37 = difference_1;
                        float param_38 = _distance_1;
                        float param_39 = h_1;
                        precise float3 _1444 = spikyGradient(param_37, param_38, param_39) * correctionScale;
                        float3 correction = _1444;
                        precise float3 _1447 = delta + correction;
                        delta = _1447;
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
        precise float3 _1454 = position_3 + delta;
        position_3 = _1454;
        float3 param_40 = position_3;
        float param_41 = params_fluid.y;
        uint param_42 = obstacleCount;
        bool _1464 = projectPositionConstraints(param_40, param_41, param_42);
        position_3 = param_40;
        bool valid = _1464;
        float3 param_43 = position_3;
        position_3 = quantizePosition(param_43);
        bool _1481;
        if (valid)
        {
            float3 param_44 = position_3;
            float param_45 = params_fluid.y;
            uint param_46 = obstacleCount;
            bool _1479 = projectPositionConstraints(param_44, param_45, param_46);
            position_3 = param_44;
            _1481 = _1479;
        }
        else
        {
            _1481 = valid;
        }
        valid = _1481;
        if (!valid)
        {
            position_3 = asfloat(2143289344u).xxx;
        }
        uint param_47 = i;
        uint param_48 = 1u - params_dispatchControl.y;
        float4 param_49 = float4(position_3, state_1.w);
        storePredicted(param_47, param_48, param_49);
        return;
    }
    if (params_dispatchControl.x == 5u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle _1520;
        _1520.px = asfloat(_804.Load(i * 28 + 0));
        _1520.py = asfloat(_804.Load(i * 28 + 4));
        _1520.pz = asfloat(_804.Load(i * 28 + 8));
        _1520.vx = asfloat(_804.Load(i * 28 + 12));
        _1520.vy = asfloat(_804.Load(i * 28 + 16));
        _1520.vz = asfloat(_804.Load(i * 28 + 20));
        _1520.massKg = asfloat(_804.Load(i * 28 + 24));
        Particle original;
        original.px = _1520.px;
        original.py = _1520.py;
        original.pz = _1520.pz;
        original.vx = _1520.vx;
        original.vy = _1520.vy;
        original.vz = _1520.vz;
        original.massKg = _1520.massKg;
        float3 previous = float3(original.px, original.py, original.pz);
        uint param_50 = i;
        uint param_51 = params_dispatchControl.y;
        float3 position_4 = predicted(param_50, param_51).xyz;
        precise float3 _1554 = position_4 - previous;
        float3 displacement = _1554;
        precise float _1558 = 1.0f / params_fluid.z;
        float inverseStep = _1558;
        precise float3 _1562 = displacement * inverseStep;
        float3 velocity = _1562;
        float radius = params_fluid.y;
        float damping = params_fluid.w;
        uint obstacleCount_1 = uint(params_counts.z);
        for (uint j_2 = 0u; j_2 < obstacleCount_1; j_2++)
        {
            float4 sphere = asfloat(_379.Load4(j_2 * 32 + 0));
            precise float3 _1590 = position_4 - sphere.xyz;
            float3 d = _1590;
            float3 param_52 = d;
            float _distance_2 = lengthStable(param_52);
            float3 param_53 = d;
            float param_54 = _distance_2;
            float3 normal = safeNormal(param_53, param_54);
            float3 param_55 = velocity;
            float3 param_56 = normal;
            float normalSpeed = dotStable(param_55, param_56);
            if (_distance_2 <= ((sphere.w + radius) + 9.9999997473787516355514526367188e-06f))
            {
                if (asfloat(_379.Load(j_2 * 32 + 28)) > 0.5f)
                {
                    precise float3 _1634 = float3(original.vx, original.vy, original.vz) - asfloat(_379.Load4(j_2 * 32 + 16)).xyz;
                    float3 relativeVelocity = _1634;
                    float3 param_57 = relativeVelocity;
                    float3 param_58 = normal;
                    float incoming = dotStable(param_57, param_58);
                    if (incoming < 0.0f)
                    {
                        precise float _1650 = 1.0f + damping;
                        precise float _1651 = (-original.massKg) * _1650;
                        precise float _1653 = _1651 * incoming;
                        float impulseMagnitude = _1653;
                        precise float3 _1657 = normal * impulseMagnitude;
                        float3 impulse = _1657;
                        precise float _1661 = 1.0f / original.massKg;
                        float inverseMass = _1661;
                        precise float3 _1664 = impulse * inverseMass;
                        precise float3 _1666 = velocity + _1664;
                        velocity = _1666;
                    }
                }
                else
                {
                    if (normalSpeed < 0.0f)
                    {
                        precise float _1674 = 1.0f + damping;
                        precise float _1676 = _1674 * normalSpeed;
                        precise float3 _1677 = normal * _1676;
                        precise float3 _1679 = velocity - _1677;
                        velocity = _1679;
                    }
                }
            }
        }
        for (uint axis = 0u; axis < 3u; axis++)
        {
            bool _1699 = position_4[axis] <= ((params_boundsMinimum[axis] + radius) + 9.9999997473787516355514526367188e-06f);
            bool _1706;
            if (_1699)
            {
                _1706 = velocity[axis] < 0.0f;
            }
            else
            {
                _1706 = _1699;
            }
            bool _1727;
            if (!_1706)
            {
                bool _1719 = position_4[axis] >= ((params_boundsMaximum[axis] - radius) - 9.9999997473787516355514526367188e-06f);
                bool _1726;
                if (_1719)
                {
                    _1726 = velocity[axis] > 0.0f;
                }
                else
                {
                    _1726 = _1719;
                }
                _1727 = _1726;
            }
            else
            {
                _1727 = _1706;
            }
            if (_1727)
            {
                precise float _1735 = velocity[axis] * (-damping);
                velocity[axis] = _1735;
            }
        }
        Particle _1758 = { position_4.x, position_4.y, position_4.z, velocity.x, velocity.y, velocity.z, original.massKg };
        _1742.Store(i * 28 + 0, asuint(_1758.px));
        _1742.Store(i * 28 + 4, asuint(_1758.py));
        _1742.Store(i * 28 + 8, asuint(_1758.pz));
        _1742.Store(i * 28 + 12, asuint(_1758.vx));
        _1742.Store(i * 28 + 16, asuint(_1758.vy));
        _1742.Store(i * 28 + 20, asuint(_1758.vz));
        _1742.Store(i * 28 + 24, asuint(_1758.massKg));
    }
}

[numthreads(64, 1, 1)]
void main(SPIRV_Cross_Input stage_input)
{
    gl_GlobalInvocationID = stage_input.gl_GlobalInvocationID;
    comp_main();
}
