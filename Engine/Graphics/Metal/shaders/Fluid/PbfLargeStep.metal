#pragma clang diagnostic ignored "-Wunused-variable"
#pragma clang diagnostic ignored "-Wmissing-prototypes"
#pragma clang diagnostic ignored "-Wmissing-braces"

#include <metal_stdlib>
#include <simd/simd.h>
#include <metal_atomic>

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

template<typename T>
[[clang::optnone]] T spvFMul(T l, T r)
{
    return fma(l, r, T(0));
}

template<typename T, int Cols, int Rows>
[[clang::optnone]] vec<T, Cols> spvFMulVectorMatrix(vec<T, Rows> v, matrix<T, Cols, Rows> m)
{
    vec<T, Cols> res = vec<T, Cols>(0);
    for (uint i = Rows; i > 0; --i)
    {
        vec<T, Cols> tmp(0);
        for (uint j = 0; j < Cols; ++j)
        {
            tmp[j] = m[j][i - 1];
        }
        res = fma(tmp, vec<T, Cols>(v[i - 1]), res);
    }
    return res;
}

template<typename T, int Cols, int Rows>
[[clang::optnone]] vec<T, Rows> spvFMulMatrixVector(matrix<T, Cols, Rows> m, vec<T, Cols> v)
{
    vec<T, Rows> res = vec<T, Rows>(0);
    for (uint i = Cols; i > 0; --i)
    {
        res = fma(m[i - 1], vec<T, Rows>(v[i - 1]), res);
    }
    return res;
}

template<typename T, int LCols, int LRows, int RCols, int RRows>
[[clang::optnone]] matrix<T, RCols, LRows> spvFMulMatrixMatrix(matrix<T, LCols, LRows> l, matrix<T, RCols, RRows> r)
{
    matrix<T, RCols, LRows> res;
    for (uint i = 0; i < RCols; i++)
    {
        vec<T, RCols> tmp(0);
        for (uint j = 0; j < LCols; j++)
        {
            tmp = fma(vec<T, RCols>(r[i][j]), l[j], tmp);
        }
        res[i] = tmp;
    }
    return res;
}

template<typename T>
[[clang::optnone]] T spvFAdd(T l, T r)
{
    return fma(T(1), l, r);
}

template<typename T>
[[clang::optnone]] T spvFSub(T l, T r)
{
    return fma(T(-1), r, l);
}

struct PredictedA
{
    float4 predictedA[1];
};

struct PredictedB
{
    float4 predictedB[1];
};

struct ParameterBuffer
{
    float4 boundsMinimum;
    float4 boundsMaximum;
    float4 gravityAndRestDensity;
    float4 fluid;
    float4 counts;
    uint4 gridDimensions;
    uint4 dispatchControl;
};

struct Sphere
{
    float4 centerRadius;
    float4 velocityDynamic;
};

struct ObstacleBuffer
{
    Sphere obstacles[1];
};

struct CellHeads
{
    uint heads[1];
};

struct NextParticle
{
    uint nextIndex[1];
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

struct ParticleInput
{
    Particle_1 inputParticles[1];
};

struct LambdaBuffer
{
    float lambda[1];
};

struct ParticleOutput
{
    Particle_1 outputParticles[1];
};

constant uint3 gl_WorkGroupSize [[maybe_unused]] = uint3(64u, 1u, 1u);

static inline __attribute__((always_inline))
uint cellIndex(thread const float3& position, constant ParameterBuffer& params)
{
    float3 local = fast::clamp((position - params.boundsMinimum.xyz) / float3(params.fluid.x), float3(0.0), float3(params.gridDimensions.xyz) - float3(1.0));
    uint3 cell = uint3(floor(local));
    return (((cell.y * params.gridDimensions.z) + cell.z) * params.gridDimensions.x) + cell.x;
}

static inline __attribute__((always_inline))
float4 predicted(thread const uint& index, thread const uint& bufferIndex, device PredictedA& _158, device PredictedB& _168)
{
    float4 _152;
    if (bufferIndex == 0u)
    {
        _152 = _158.predictedA[index];
    }
    else
    {
        _152 = _168.predictedB[index];
    }
    return _152;
}

static inline __attribute__((always_inline))
void sortCell(thread const uint& cell, thread const uint& particleCount, device CellHeads& _684, device NextParticle& _710)
{
    uint current = _684.heads[cell];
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
            uint next = _710.nextIndex[current];
            if ((sortedHead == 4294967295u) || (current < sortedHead))
            {
                _710.nextIndex[current] = sortedHead;
                sortedHead = current;
            }
            else
            {
                uint previous = sortedHead;
                uint following = _710.nextIndex[previous];
                while ((following != 4294967295u) && (following < current))
                {
                    previous = following;
                    following = _710.nextIndex[previous];
                }
                _710.nextIndex[current] = following;
                _710.nextIndex[previous] = current;
            }
            current = next;
            continue;
        }
        else
        {
            break;
        }
    }
    _684.heads[cell] = sortedHead;
}

static inline __attribute__((always_inline))
float poly6(thread const float& distanceSquared, thread const float& radius, constant ParameterBuffer& params)
{
    float radiusSquared = spvFMul(radius, radius);
    if (distanceSquared >= radiusSquared)
    {
        return 0.0;
    }
    float term = spvFSub(radiusSquared, distanceSquared);
    float value = spvFMul(spvFMul(spvFMul(params.boundsMinimum.w, term), term), term);
    return value;
}

static inline __attribute__((always_inline))
int3 particleCell(thread const float3& position, constant ParameterBuffer& params)
{
    return int3(fast::clamp(floor((position - params.boundsMinimum.xyz) / float3(params.fluid.x)), float3(0.0), float3(params.gridDimensions.xyz) - float3(1.0)));
}

static inline __attribute__((always_inline))
uint flattenCell(thread const int3& cell, constant ParameterBuffer& params)
{
    return (((uint(cell.y) * params.gridDimensions.z) + uint(cell.z)) * params.gridDimensions.x) + uint(cell.x);
}

static inline __attribute__((always_inline))
float dotStable(thread const float3& a, thread const float3& b)
{
    float x = spvFMul(a.x, b.x);
    float y = spvFMul(a.y, b.y);
    float z = spvFMul(a.z, b.z);
    float xy = spvFAdd(x, y);
    return spvFAdd(xy, z);
}

static inline __attribute__((always_inline))
float3 spikyGradient(thread const float3& difference, thread const float& _distance, thread const float& radius, constant ParameterBuffer& params)
{
    if ((_distance <= 9.9999999747524270787835121154785e-07) || (_distance >= radius))
    {
        return float3(0.0);
    }
    float delta = spvFSub(radius, _distance);
    float scale = spvFMul(spvFMul(params.boundsMaximum.w, delta), delta) / _distance;
    float3 result = difference * scale;
    return result;
}

static inline __attribute__((always_inline))
float lengthStable(thread const float3& value)
{
    float3 param = value;
    float3 param_1 = value;
    return precise::sqrt(dotStable(param, param_1));
}

static inline __attribute__((always_inline))
float3 safeNormal(thread const float3& value, thread const float& magnitude)
{
    float3 _254;
    if (magnitude > 9.9999999392252902907785028219223e-09)
    {
        _254 = value * (1.0 / magnitude);
    }
    else
    {
        _254 = float3(0.0, 1.0, 0.0);
    }
    return _254;
}

static inline __attribute__((always_inline))
float lengthStable2(thread const float2& value)
{
    float x = spvFMul(value.x, value.x);
    float z = spvFMul(value.y, value.y);
    float sum = spvFAdd(x, z);
    return precise::sqrt(sum);
}

static inline __attribute__((always_inline))
bool positionFeasible(thread const float3& position, thread const float& radius, thread const uint& obstacleCount, constant ParameterBuffer& params, device ObstacleBuffer& _379)
{
    for (uint axis = 0u; axis < 3u; axis++)
    {
        bool _344 = position[axis] < ((params.boundsMinimum[axis] + radius) - 9.9999997473787516355514526367188e-06);
        bool _358;
        if (!_344)
        {
            _358 = position[axis] > ((params.boundsMaximum[axis] - radius) + 9.9999997473787516355514526367188e-06);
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
        float4 sphere = _379.obstacles[j].centerRadius;
        float3 param = position - sphere.xyz;
        if (lengthStable(param) < ((sphere.w + radius) - 9.9999997473787516355514526367188e-06))
        {
            return false;
        }
    }
    return true;
}

static inline __attribute__((always_inline))
bool projectPositionConstraints(thread float3& position, thread const float& radius, thread const uint& obstacleCount, constant ParameterBuffer& params, device ObstacleBuffer& _379)
{
    float _559;
    float2 _569;
    for (uint iteration = 0u; iteration < 64u; iteration++)
    {
        float3 before = position;
        position = fast::clamp(position, spvFAdd(params.boundsMinimum.xyz, float3(radius)), spvFSub(params.boundsMaximum.xyz, float3(radius)));
        for (uint j = 0u; j < obstacleCount; j++)
        {
            float4 sphere = _379.obstacles[j].centerRadius;
            float3 offset = spvFSub(position, sphere.xyz);
            float3 param = offset;
            float _distance = lengthStable(param);
            float minimumDistance = spvFAdd(sphere.w, radius);
            if (_distance < minimumDistance)
            {
                float3 param_1 = offset;
                float param_2 = _distance;
                float3 normal = safeNormal(param_1, param_2);
                float3 projectedOffset = normal * minimumDistance;
                position = spvFAdd(sphere.xyz, projectedOffset);
            }
        }
        float floorY = spvFAdd(params.boundsMinimum.y, radius);
        if (position.y <= (floorY + 9.9999997473787516355514526367188e-05))
        {
            position.y = fast::max(position.y, floorY);
            for (uint j_1 = 0u; j_1 < obstacleCount; j_1++)
            {
                float4 sphere_1 = _379.obstacles[j_1].centerRadius;
                float separation = spvFAdd(sphere_1.w, radius);
                float centerToFloor = spvFSub(floorY, sphere_1.y);
                bool _518 = centerToFloor >= 0.0;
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
                float minimumHorizontal = precise::sqrt(fast::max(0.0, spvFSub(spvFMul(separation, separation), spvFMul(centerToFloor, centerToFloor))));
                float2 horizontalOffset = spvFSub(position.xz, sphere_1.xz);
                float2 param_3 = horizontalOffset;
                float horizontal = lengthStable2(param_3);
                if (horizontal >= minimumHorizontal)
                {
                    continue;
                }
                if (horizontal > 9.9999999392252902907785028219223e-09)
                {
                    _559 = 1.0 / horizontal;
                }
                else
                {
                    _559 = 0.0;
                }
                float inverseHorizontal = _559;
                if (horizontal > 9.9999999392252902907785028219223e-09)
                {
                    _569 = horizontalOffset * inverseHorizontal;
                }
                else
                {
                    _569 = float2(1.0, 0.0);
                }
                float2 direction = _569;
                float2 projectedOffset_1 = direction * minimumHorizontal;
                float2 _585 = spvFAdd(sphere_1.xz, projectedOffset_1);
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
        if (positionFeasible(param_4, param_5, param_6, params, _379))
        {
            return true;
        }
        float3 motion = position - before;
        float3 param_7 = motion;
        float3 param_8 = motion;
        if (dotStable(param_7, param_8) <= 9.9999998245167004418121337039338e-15)
        {
            break;
        }
    }
    float3 param_9 = position;
    float param_10 = radius;
    uint param_11 = obstacleCount;
    return positionFeasible(param_9, param_10, param_11, params, _379);
}

static inline __attribute__((always_inline))
float3 quantizePosition(thread const float3& value)
{
    return (sign(value) * floor((abs(value) / float3(1.52587890625e-05)) + float3(0.5))) * 1.52587890625e-05;
}

static inline __attribute__((always_inline))
void storePredicted(thread const uint& index, thread const uint& bufferIndex, thread const float4& value, device PredictedA& _158, device PredictedB& _168)
{
    if (bufferIndex == 0u)
    {
        _158.predictedA[index] = value;
    }
    else
    {
        _168.predictedB[index] = value;
    }
}

kernel void main0(device PredictedA& _158 [[buffer(5)]], device PredictedB& _168 [[buffer(6)]], constant ParameterBuffer& params [[buffer(1)]], device ObstacleBuffer& _379 [[buffer(2)]], device CellHeads& _684 [[buffer(3)]], device NextParticle& _710 [[buffer(4)]], device ParticleInput& _804 [[buffer(0)]], device LambdaBuffer& _1181 [[buffer(7)]], device ParticleOutput& _1742 [[buffer(8)]], uint3 gl_GlobalInvocationID [[thread_position_in_grid]])
{
    uint i = gl_GlobalInvocationID.x;
    uint particleCount = uint(params.counts.x);
    uint cellCount = params.gridDimensions.w;
    if (params.dispatchControl.x == 0u)
    {
        if (i < cellCount)
        {
            _684.heads[i] = 4294967295u;
        }
        return;
    }
    if (params.dispatchControl.x == 1u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle p;
        p.px = _804.inputParticles[i].px;
        p.py = _804.inputParticles[i].py;
        p.pz = _804.inputParticles[i].pz;
        p.vx = _804.inputParticles[i].vx;
        p.vy = _804.inputParticles[i].vy;
        p.vz = _804.inputParticles[i].vz;
        p.massKg = _804.inputParticles[i].massKg;
        float dtSquared = spvFMul(params.fluid.z, params.fluid.z);
        float3 velocityStep = float3(p.vx, p.vy, p.vz) * params.fluid.z;
        float3 gravityStep = params.gravityAndRestDensity.xyz * dtSquared;
        float3 position = spvFAdd(spvFAdd(float3(p.px, p.py, p.pz), velocityStep), gravityStep);
        _158.predictedA[i] = float4(position, p.massKg);
        float3 param = position;
        uint cell = cellIndex(param, params);
        uint _876 = atomic_exchange_explicit((device atomic_uint*)&_684.heads[cell], i, memory_order_relaxed);
        _710.nextIndex[i] = _876;
        return;
    }
    if (params.dispatchControl.x == 2u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_1 = i;
        uint param_2 = params.dispatchControl.y;
        float3 position_1 = predicted(param_1, param_2, _158, _168).xyz;
        float3 param_3 = position_1;
        uint cell_1 = cellIndex(param_3, params);
        uint _906 = atomic_exchange_explicit((device atomic_uint*)&_684.heads[cell_1], i, memory_order_relaxed);
        _710.nextIndex[i] = _906;
        return;
    }
    if (params.dispatchControl.x == 6u)
    {
        if (i < cellCount)
        {
            uint param_4 = i;
            uint param_5 = particleCount;
            sortCell(param_4, param_5, _684, _710);
        }
        return;
    }
    if (params.dispatchControl.x == 3u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_6 = i;
        uint param_7 = params.dispatchControl.y;
        float4 state = predicted(param_6, param_7, _158, _168);
        float3 position_2 = state.xyz;
        float h = params.fluid.x;
        float restDensity = params.gravityAndRestDensity.w;
        float param_8 = 0.0;
        float param_9 = h;
        float density = spvFMul(state.w, poly6(param_8, param_9, params));
        float3 gradientSum = float3(0.0);
        float gradientSquares = 0.0;
        float3 param_10 = position_2;
        int3 centerCell = particleCell(param_10, params);
        uint cursorCount = 0u;
        int _972 = max((centerCell.y - 1), 0);
        spvUnsafeArray<uint, 27> cursors;
        for (int cy = _972; cy <= min((centerCell.y + 1), (int(params.gridDimensions.y) - 1)); cy++)
        {
            int _992 = max((centerCell.z - 1), 0);
            for (int cz = _992; cz <= min((centerCell.z + 1), (int(params.gridDimensions.z) - 1)); cz++)
            {
                int _1012 = max((centerCell.x - 1), 0);
                for (int cx = _1012; cx <= min((centerCell.x + 1), (int(params.gridDimensions.x) - 1)); cx++)
                {
                    uint _1032 = cursorCount;
                    cursorCount = _1032 + uint(1);
                    int3 param_11 = int3(cx, cy, cz);
                    cursors[_1032] = _684.heads[flattenCell(param_11, params)];
                }
            }
        }
        uint guardCount = 0u;
        for (;;)
        {
            uint _1055 = guardCount;
            uint _1056 = _1055 + uint(1);
            guardCount = _1056;
            uint _1059 = uint(params.counts.x);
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
                cursors[selected] = _710.nextIndex[j];
                if (j != i)
                {
                    uint param_12 = j;
                    uint param_13 = params.dispatchControl.y;
                    float4 other = predicted(param_12, param_13, _158, _168);
                    float3 difference = spvFSub(position_2, other.xyz);
                    float3 param_14 = difference;
                    float3 param_15 = difference;
                    float distanceSquared = dotStable(param_14, param_15);
                    if (distanceSquared < (h * h))
                    {
                        float _distance = precise::sqrt(distanceSquared);
                        float param_16 = distanceSquared;
                        float param_17 = h;
                        density = spvFAdd(density, spvFMul(other.w, poly6(param_16, param_17, params)));
                        float3 param_18 = difference;
                        float param_19 = _distance;
                        float param_20 = h;
                        float3 gradient = spikyGradient(param_18, param_19, param_20, params) * (other.w / restDensity);
                        gradientSum = spvFAdd(gradientSum, gradient);
                        float3 param_21 = gradient;
                        float3 param_22 = gradient;
                        gradientSquares = spvFAdd(gradientSquares, dotStable(param_21, param_22));
                    }
                }
                continue;
            }
            else
            {
                break;
            }
        }
        float constraint = spvFSub(density / restDensity, 1.019999980926513671875);
        float3 param_23 = gradientSum;
        float3 param_24 = gradientSum;
        float gradientSumSquares = dotStable(param_23, param_24);
        float denominator = spvFAdd(spvFAdd(gradientSquares, gradientSumSquares), 9.9999999747524270787835121154785e-07);
        _1181.lambda[i] = (-fast::max(0.0, constraint)) / denominator;
        return;
    }
    if (params.dispatchControl.x == 4u)
    {
        if (i >= particleCount)
        {
            return;
        }
        uint param_25 = i;
        uint param_26 = params.dispatchControl.y;
        float4 state_1 = predicted(param_25, param_26, _158, _168);
        float3 position_3 = state_1.xyz;
        float h_1 = params.fluid.x;
        float restDensity_1 = params.gravityAndRestDensity.w;
        float param_27 = spvFMul(spvFMul(0.300000011920928955078125, h_1), spvFMul(0.300000011920928955078125, h_1));
        float param_28 = h_1;
        float reference = fast::max(poly6(param_27, param_28, params), 9.9999999747524270787835121154785e-07);
        float3 delta = float3(0.0);
        float3 param_29 = position_3;
        int3 centerCell_1 = particleCell(param_29, params);
        uint cursorCount_1 = 0u;
        int _1241 = max((centerCell_1.y - 1), 0);
        spvUnsafeArray<uint, 27> cursors_1;
        for (int cy_1 = _1241; cy_1 <= min((centerCell_1.y + 1), (int(params.gridDimensions.y) - 1)); cy_1++)
        {
            int _1261 = max((centerCell_1.z - 1), 0);
            for (int cz_1 = _1261; cz_1 <= min((centerCell_1.z + 1), (int(params.gridDimensions.z) - 1)); cz_1++)
            {
                int _1281 = max((centerCell_1.x - 1), 0);
                for (int cx_1 = _1281; cx_1 <= min((centerCell_1.x + 1), (int(params.gridDimensions.x) - 1)); cx_1++)
                {
                    uint _1298 = cursorCount_1;
                    cursorCount_1 = _1298 + uint(1);
                    int3 param_30 = int3(cx_1, cy_1, cz_1);
                    cursors_1[_1298] = _684.heads[flattenCell(param_30, params)];
                }
            }
        }
        uint guardCount_1 = 0u;
        for (;;)
        {
            uint _1321 = guardCount_1;
            uint _1322 = _1321 + uint(1);
            guardCount_1 = _1322;
            uint _1325 = uint(params.counts.x);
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
                cursors_1[selected_1] = _710.nextIndex[j_1];
                if (j_1 != i)
                {
                    uint param_31 = j_1;
                    uint param_32 = params.dispatchControl.y;
                    float4 other_1 = predicted(param_31, param_32, _158, _168);
                    float3 difference_1 = spvFSub(position_3, other_1.xyz);
                    float3 param_33 = difference_1;
                    float3 param_34 = difference_1;
                    float distanceSquared_1 = dotStable(param_33, param_34);
                    if (distanceSquared_1 < (h_1 * h_1))
                    {
                        float _distance_1 = precise::sqrt(distanceSquared_1);
                        float ratioDistanceSquared = spvFMul(_distance_1, _distance_1);
                        float param_35 = ratioDistanceSquared;
                        float param_36 = h_1;
                        float ratio = poly6(param_35, param_36, params) / reference;
                        float ratioSquared = spvFMul(ratio, ratio);
                        float ratioFourth = spvFMul(ratioSquared, ratioSquared);
                        float artificialPressure = spvFMul(-9.9999997473787516355514526367188e-06, ratioFourth);
                        float pressure = spvFAdd(spvFAdd(_1181.lambda[i], _1181.lambda[j_1]), artificialPressure);
                        float correctionScale = spvFMul(other_1.w, pressure) / restDensity_1;
                        float3 param_37 = difference_1;
                        float param_38 = _distance_1;
                        float param_39 = h_1;
                        float3 correction = spikyGradient(param_37, param_38, param_39, params) * correctionScale;
                        delta = spvFAdd(delta, correction);
                    }
                }
                continue;
            }
            else
            {
                break;
            }
        }
        uint obstacleCount = uint(params.counts.z);
        position_3 = spvFAdd(position_3, delta);
        float3 param_40 = position_3;
        float param_41 = params.fluid.y;
        uint param_42 = obstacleCount;
        bool _1464 = projectPositionConstraints(param_40, param_41, param_42, params, _379);
        position_3 = param_40;
        bool valid = _1464;
        float3 param_43 = position_3;
        position_3 = quantizePosition(param_43);
        bool _1481;
        if (valid)
        {
            float3 param_44 = position_3;
            float param_45 = params.fluid.y;
            uint param_46 = obstacleCount;
            bool _1479 = projectPositionConstraints(param_44, param_45, param_46, params, _379);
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
            position_3 = float3(as_type<float>(2143289344u));
        }
        uint param_47 = i;
        uint param_48 = 1u - params.dispatchControl.y;
        float4 param_49 = float4(position_3, state_1.w);
        storePredicted(param_47, param_48, param_49, _158, _168);
        return;
    }
    if (params.dispatchControl.x == 5u)
    {
        if (i >= particleCount)
        {
            return;
        }
        Particle original;
        original.px = _804.inputParticles[i].px;
        original.py = _804.inputParticles[i].py;
        original.pz = _804.inputParticles[i].pz;
        original.vx = _804.inputParticles[i].vx;
        original.vy = _804.inputParticles[i].vy;
        original.vz = _804.inputParticles[i].vz;
        original.massKg = _804.inputParticles[i].massKg;
        float3 previous = float3(original.px, original.py, original.pz);
        uint param_50 = i;
        uint param_51 = params.dispatchControl.y;
        float3 position_4 = predicted(param_50, param_51, _158, _168).xyz;
        float3 displacement = spvFSub(position_4, previous);
        float inverseStep = 1.0 / params.fluid.z;
        float3 velocity = displacement * inverseStep;
        float radius = params.fluid.y;
        float damping = params.fluid.w;
        uint obstacleCount_1 = uint(params.counts.z);
        for (uint j_2 = 0u; j_2 < obstacleCount_1; j_2++)
        {
            float4 sphere = _379.obstacles[j_2].centerRadius;
            float3 d = spvFSub(position_4, sphere.xyz);
            float3 param_52 = d;
            float _distance_2 = lengthStable(param_52);
            float3 param_53 = d;
            float param_54 = _distance_2;
            float3 normal = safeNormal(param_53, param_54);
            float3 param_55 = velocity;
            float3 param_56 = normal;
            float normalSpeed = dotStable(param_55, param_56);
            if (_distance_2 <= ((sphere.w + radius) + 9.9999997473787516355514526367188e-06))
            {
                if (((device float*)&_379.obstacles[j_2].velocityDynamic)[3u] > 0.5)
                {
                    float3 relativeVelocity = spvFSub(float3(original.vx, original.vy, original.vz), _379.obstacles[j_2].velocityDynamic.xyz);
                    float3 param_57 = relativeVelocity;
                    float3 param_58 = normal;
                    float incoming = dotStable(param_57, param_58);
                    if (incoming < 0.0)
                    {
                        float impulseMagnitude = spvFMul(spvFMul(-original.massKg, spvFAdd(1.0, damping)), incoming);
                        float3 impulse = normal * impulseMagnitude;
                        float inverseMass = 1.0 / original.massKg;
                        velocity = spvFAdd(velocity, impulse * inverseMass);
                    }
                }
                else
                {
                    if (normalSpeed < 0.0)
                    {
                        velocity = spvFSub(velocity, normal * spvFMul(spvFAdd(1.0, damping), normalSpeed));
                    }
                }
            }
        }
        for (uint axis = 0u; axis < 3u; axis++)
        {
            bool _1699 = position_4[axis] <= ((params.boundsMinimum[axis] + radius) + 9.9999997473787516355514526367188e-06);
            bool _1706;
            if (_1699)
            {
                _1706 = velocity[axis] < 0.0;
            }
            else
            {
                _1706 = _1699;
            }
            bool _1727;
            if (!_1706)
            {
                bool _1719 = position_4[axis] >= ((params.boundsMaximum[axis] - radius) - 9.9999997473787516355514526367188e-06);
                bool _1726;
                if (_1719)
                {
                    _1726 = velocity[axis] > 0.0;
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
                velocity[axis] = spvFMul(velocity[axis], -damping);
            }
        }
        Particle _1758 = Particle{ position_4.x, position_4.y, position_4.z, velocity.x, velocity.y, velocity.z, original.massKg };
        _1742.outputParticles[i].px = _1758.px;
        _1742.outputParticles[i].py = _1758.py;
        _1742.outputParticles[i].pz = _1758.pz;
        _1742.outputParticles[i].vx = _1758.vx;
        _1742.outputParticles[i].vy = _1758.vy;
        _1742.outputParticles[i].vz = _1758.vz;
        _1742.outputParticles[i].massKg = _1758.massKg;
    }
}

