struct Parameters
{
    float4 originAndDt;
    float4 extentAndTime;
    float4 countsAndStyle;
    float4 seedAndFlags;
};

struct Cell
{
    float4 densityTemperatureVelocityXY;
    float4 velocityZMaterialXYZ;
};

static const uint3 gl_WorkGroupSize = uint3(64u, 1u, 1u);

static const float _1891[6] = { 0.0f, 0.04500000178813934326171875f, 0.085000000894069671630859375f, 0.0199999995529651641845703125f, 0.119999997317790985107421875f, 0.064999997615814208984375f };
static const float _1911[6] = { 0.819999992847442626953125f, 0.959999978542327880859375f, 1.0299999713897705078125f, 0.7799999713897705078125f, 0.930000007152557373046875f, 0.86000001430511474609375f };
static const float _1942[6] = { 0.119999997317790985107421875f, 0.910000026226043701171875f, 2.03999996185302734375f, 3.0799999237060546875f, 4.179999828338623046875f, 5.2600002288818359375f };
static const float _1969[6] = { 1.5499999523162841796875f, 2.0799999237060546875f, 1.7599999904632568359375f, 1.37999999523162841796875f, 2.1600000858306884765625f, 1.7200000286102294921875f };
static const float _2012[6] = { -0.100000001490116119384765625f, 0.800000011920928955078125f, 0.2800000011920928955078125f, -0.3400000035762786865234375f, 0.7200000286102294921875f, -0.180000007152557373046875f };
static const float _2243[6] = { 1.019999980926513671875f, 1.12000000476837158203125f, 1.2000000476837158203125f, 1.2799999713897705078125f, 1.36000001430511474609375f, 1.440000057220458984375f };
static const float _2259[6] = { 0.4199999868869781494140625f, 0.4000000059604644775390625f, 0.37999999523162841796875f, 0.36000001430511474609375f, 0.3400000035762786865234375f, 0.319999992847442626953125f };
static const float _2298[6] = { 0.180000007152557373046875f, 1.2799999713897705078125f, 2.349999904632568359375f, 3.4100000858306884765625f, 4.480000019073486328125f, 5.55000019073486328125f };
static const float _2538[7] = { 0.119999997317790985107421875f, 0.310000002384185791015625f, 0.4900000095367431640625f, 0.7200000286102294921875f, 0.910000026226043701171875f, 1.08000004291534423828125f, 0.579999983310699462890625f };
static const float _2556[7] = { 0.7400000095367431640625f, 0.819999992847442626953125f, 0.7799999713897705078125f, 0.87999999523162841796875f, 0.7599999904632568359375f, 0.839999973773956298828125f, 0.89999997615814208984375f };
static const float _2597[7] = { 0.2199999988079071044921875f, 1.14999997615814208984375f, 2.11999988555908203125f, 3.1800000667572021484375f, 4.230000019073486328125f, 5.1700000762939453125f, 5.780000209808349609375f };
static const float _2614[7] = { 0.550000011920928955078125f, 0.959999978542327880859375f, 1.2599999904632568359375f, 0.680000007152557373046875f, 1.4500000476837158203125f, 0.910000026226043701171875f, 1.17999994754791259765625f };
static const float _2645[7] = { 0.660000026226043701171875f, 1.39999997615814208984375f, 2.11999988555908203125f, 1.019999980926513671875f, 2.480000019073486328125f, 1.67999994754791259765625f, 2.7599999904632568359375f };

ByteAddressBuffer _RESERVED_IDENTIFIER_FIXUP_226 : register(t0, space0);
ByteAddressBuffer _RESERVED_IDENTIFIER_FIXUP_662 : register(t1, space0);
RWByteAddressBuffer _RESERVED_IDENTIFIER_FIXUP_3101 : register(u2, space0);

static uint3 gl_GlobalInvocationID;
struct SPIRV_Cross_Input
{
    uint3 gl_GlobalInvocationID : SV_DispatchThreadID;
};

float smooth_volume(float a, float b, float value)
{
    float t = clamp((value - a) / (b - a), 0.0f, 1.0f);
    return (t * t) * (3.0f - (2.0f * t));
}

uint cell_index(uint3 p, uint3 dims)
{
    return (((p.z * dims.y) + p.y) * dims.x) + p.x;
}

Cell sample_cell(float3 world, Parameters params, uint3 dims, float3 spacing)
{
    float3 grid = ((world - params.originAndDt.xyz) / spacing) - 0.5f.xxx;
    bool _RESERVED_IDENTIFIER_FIXUP_175 = any(bool3(grid.x < (-1.0f).xxx.x, grid.y < (-1.0f).xxx.y, grid.z < (-1.0f).xxx.z));
    bool _RESERVED_IDENTIFIER_FIXUP_184;
    if (!_RESERVED_IDENTIFIER_FIXUP_175)
    {
        float3 _112 = float3(dims);
        _RESERVED_IDENTIFIER_FIXUP_184 = any(bool3(grid.x > _112.x, grid.y > _112.y, grid.z > _112.z));
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_184 = _RESERVED_IDENTIFIER_FIXUP_175;
    }
    if (_RESERVED_IDENTIFIER_FIXUP_184)
    {
        Cell air;
        air.densityTemperatureVelocityXY = float4(0.0f, 293.149993896484375f, 0.0f, 0.0f);
        air.velocityZMaterialXYZ = 0.0f.xxxx;
        return air;
    }
    grid = clamp(grid, 0.0f.xxx, float3(dims) - 1.0f.xxx);
    uint3 lo = uint3(floor(grid));
    uint3 hi = min((lo + uint3(1u, 1u, 1u)), (dims - uint3(1u, 1u, 1u)));
    float3 t = grid - float3(lo);
    uint3 param = uint3(lo.x, lo.y, lo.z);
    uint3 param_1 = dims;
    uint3 param_2 = param;
    uint3 param_3 = param_1;
    uint _RESERVED_IDENTIFIER_FIXUP_237 = cell_index(param_2, param_3);
    Cell c000;
    c000.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_237 * 32 + 0));
    c000.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_237 * 32 + 16));
    uint3 param_2_1 = uint3(hi.x, lo.y, lo.z);
    uint3 param_3_1 = dims;
    uint3 param_4 = param_2_1;
    uint3 param_5 = param_3_1;
    uint _RESERVED_IDENTIFIER_FIXUP_256 = cell_index(param_4, param_5);
    Cell c100;
    c100.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_256 * 32 + 0));
    c100.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_256 * 32 + 16));
    uint3 param_4_1 = uint3(lo.x, hi.y, lo.z);
    uint3 param_5_1 = dims;
    uint3 param_6 = param_4_1;
    uint3 param_7 = param_5_1;
    uint _RESERVED_IDENTIFIER_FIXUP_274 = cell_index(param_6, param_7);
    Cell c010;
    c010.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_274 * 32 + 0));
    c010.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_274 * 32 + 16));
    uint3 param_6_1 = uint3(hi.x, hi.y, lo.z);
    uint3 param_7_1 = dims;
    uint3 param_8 = param_6_1;
    uint3 param_9 = param_7_1;
    uint _RESERVED_IDENTIFIER_FIXUP_292 = cell_index(param_8, param_9);
    Cell c110;
    c110.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_292 * 32 + 0));
    c110.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_292 * 32 + 16));
    uint3 param_8_1 = uint3(lo.x, lo.y, hi.z);
    uint3 param_9_1 = dims;
    uint3 param_10 = param_8_1;
    uint3 param_11 = param_9_1;
    uint _RESERVED_IDENTIFIER_FIXUP_310 = cell_index(param_10, param_11);
    Cell c001;
    c001.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_310 * 32 + 0));
    c001.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_310 * 32 + 16));
    uint3 param_10_1 = uint3(hi.x, lo.y, hi.z);
    uint3 param_11_1 = dims;
    uint3 param_12 = param_10_1;
    uint3 param_13 = param_11_1;
    uint _RESERVED_IDENTIFIER_FIXUP_328 = cell_index(param_12, param_13);
    Cell c101;
    c101.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_328 * 32 + 0));
    c101.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_328 * 32 + 16));
    uint3 param_12_1 = uint3(lo.x, hi.y, hi.z);
    uint3 param_13_1 = dims;
    uint3 param_14 = param_12_1;
    uint3 param_15 = param_13_1;
    uint _RESERVED_IDENTIFIER_FIXUP_346 = cell_index(param_14, param_15);
    Cell c011;
    c011.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_346 * 32 + 0));
    c011.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_346 * 32 + 16));
    uint3 param_14_1 = uint3(hi.x, hi.y, hi.z);
    uint3 param_15_1 = dims;
    uint3 param_16 = param_14_1;
    uint3 param_17 = param_15_1;
    uint _RESERVED_IDENTIFIER_FIXUP_364 = cell_index(param_16, param_17);
    Cell c111;
    c111.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_364 * 32 + 0));
    c111.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(_RESERVED_IDENTIFIER_FIXUP_364 * 32 + 16));
    Cell result;
    result.densityTemperatureVelocityXY = lerp(lerp(lerp(c000.densityTemperatureVelocityXY, c100.densityTemperatureVelocityXY, t.x.xxxx), lerp(c010.densityTemperatureVelocityXY, c110.densityTemperatureVelocityXY, t.x.xxxx), t.y.xxxx), lerp(lerp(c001.densityTemperatureVelocityXY, c101.densityTemperatureVelocityXY, t.x.xxxx), lerp(c011.densityTemperatureVelocityXY, c111.densityTemperatureVelocityXY, t.x.xxxx), t.y.xxxx), t.z.xxxx);
    result.velocityZMaterialXYZ = lerp(lerp(lerp(c000.velocityZMaterialXYZ, c100.velocityZMaterialXYZ, t.x.xxxx), lerp(c010.velocityZMaterialXYZ, c110.velocityZMaterialXYZ, t.x.xxxx), t.y.xxxx), lerp(lerp(c001.velocityZMaterialXYZ, c101.velocityZMaterialXYZ, t.x.xxxx), lerp(c011.velocityZMaterialXYZ, c111.velocityZMaterialXYZ, t.x.xxxx), t.y.xxxx), t.z.xxxx);
    float4 weight0 = float4(((1.0f - t.x) * (1.0f - t.y)) * (1.0f - t.z), (t.x * (1.0f - t.y)) * (1.0f - t.z), ((1.0f - t.x) * t.y) * (1.0f - t.z), (t.x * t.y) * (1.0f - t.z));
    float4 weight1 = float4(((1.0f - t.x) * (1.0f - t.y)) * t.z, (t.x * (1.0f - t.y)) * t.z, ((1.0f - t.x) * t.y) * t.z, (t.x * t.y) * t.z);
    float sampledDensity = max(0.0f, result.densityTemperatureVelocityXY.x);
    float3 _614 = ((((((((c000.velocityZMaterialXYZ.yzw * c000.densityTemperatureVelocityXY.x) * weight0.x) + ((c100.velocityZMaterialXYZ.yzw * c100.densityTemperatureVelocityXY.x) * weight0.y)) + ((c010.velocityZMaterialXYZ.yzw * c010.densityTemperatureVelocityXY.x) * weight0.z)) + ((c110.velocityZMaterialXYZ.yzw * c110.densityTemperatureVelocityXY.x) * weight0.w)) + ((c001.velocityZMaterialXYZ.yzw * c001.densityTemperatureVelocityXY.x) * weight1.x)) + ((c101.velocityZMaterialXYZ.yzw * c101.densityTemperatureVelocityXY.x) * weight1.y)) + ((c011.velocityZMaterialXYZ.yzw * c011.densityTemperatureVelocityXY.x) * weight1.z)) + ((c111.velocityZMaterialXYZ.yzw * c111.densityTemperatureVelocityXY.x) * weight1.w);
    float3 _RESERVED_IDENTIFIER_FIXUP_626 = _614;
    float3 weightedMaterial = _RESERVED_IDENTIFIER_FIXUP_626;
    float3 _RESERVED_IDENTIFIER_FIXUP_630;
    if (sampledDensity > 9.9999999747524270787835121154785e-07f)
    {
        _RESERVED_IDENTIFIER_FIXUP_630 = weightedMaterial / sampledDensity.xxx;
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_630 = 0.0f.xxx;
    }
    result.velocityZMaterialXYZ.y = _RESERVED_IDENTIFIER_FIXUP_630.x;
    result.velocityZMaterialXYZ.z = _RESERVED_IDENTIFIER_FIXUP_630.y;
    result.velocityZMaterialXYZ.w = _RESERVED_IDENTIFIER_FIXUP_630.z;
    result.densityTemperatureVelocityXY.y = max(293.149993896484375f, result.densityTemperatureVelocityXY.y);
    return result;
}

float turbulence_volume(float3 p, uint seed)
{
    float phase = float(seed & 65535u) * 9.6999996458180248737335205078125e-05f;
    return ((0.5f + (0.2199999988079071044921875f * sin((((8.1000003814697265625f * p.x) + (4.69999980926513671875f * p.y)) - (5.19999980926513671875f * p.z)) + phase))) + (0.180000007152557373046875f * sin(((((-3.400000095367431640625f) * p.x) + (7.30000019073486328125f * p.y)) + (9.19999980926513671875f * p.z)) + (phase * 1.7000000476837158203125f)))) + (0.100000001490116119384765625f * sin((((5.900000095367431640625f * p.x) - (8.3999996185302734375f * p.y)) + (3.099999904632568359375f * p.z)) - (phase * 0.62999999523162841796875f)));
}

void fluid_smoke_volume_step_inner()
{
    uint index = gl_GlobalInvocationID.x;
    uint3 dims = uint3(asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(32)).xyz);
    uint count = (dims.x * dims.y) * dims.z;
    if (index >= count)
    {
        return;
    }
    uint x = index % dims.x;
    uint y = (index / dims.x) % dims.y;
    uint z = index / (dims.x * dims.y);
    uint3 cell = uint3(x, y, z);
    float3 spacing = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(16)).xyz / float3(dims);
    float3 origin = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(0)).xyz;
    float3 maximum = origin + asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(16)).xyz;
    float dt = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load(12));
    float effectTime = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load(28));
    uint style = uint(asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load(44)) + 0.5f);
    uint seed = uint(asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load(48)));
    float time = effectTime - ((style == 1u) ? 1.10000002384185791015625f : 0.0f);
    float headHeight = (0.519999980926513671875f + (0.89999997615814208984375f * time)) + ((0.02999999932944774627685546875f * time) * time);
    float headRiseSpeed = 0.89999997615814208984375f + (0.0599999986588954925537109375f * time);
    float _RESERVED_IDENTIFIER_FIXUP_771;
    if (style == 2u)
    {
        _RESERVED_IDENTIFIER_FIXUP_771 = 0.0f;
    }
    else
    {
        float param = 0.7200000286102294921875f;
        float param_1 = 1.019999980926513671875f;
        float param_2 = time;
        float param_3 = 4.650000095367431640625f;
        float param_4 = 5.150000095367431640625f;
        float param_5 = time;
        float param_6 = param;
        float param_7 = param_1;
        float param_8 = param_2;
        float param_9 = param_3;
        float param_10 = param_4;
        float param_11 = param_5;
        _RESERVED_IDENTIFIER_FIXUP_771 = smooth_volume(param_6, param_7, param_8) * (1.0f - smooth_volume(param_9, param_10, param_11));
    }
    float circulationWindow = _RESERVED_IDENTIFIER_FIXUP_771;
    float radiusProgress = clamp((time - 0.7200000286102294921875f) / 0.930000007152557373046875f, 0.0f, 1.0f);
    float param_6_1 = 0.7200000286102294921875f;
    float param_7_1 = 1.64999997615814208984375f;
    float param_8_1 = time;
    float param_12 = param_6_1;
    float param_13 = param_7_1;
    float param_14 = param_8_1;
    float headRadius = (0.07999999821186065673828125f + (0.7200000286102294921875f * smooth_volume(param_12, param_13, param_14))) + (0.180000007152557373046875f * max(0.0f, time - 1.64999997615814208984375f));
    float headRadiusRate = (((4.320000171661376953125f * radiusProgress) * (1.0f - radiusProgress)) / 0.930000007152557373046875f) + ((time > 1.64999997615814208984375f) ? 0.180000007152557373046875f : 0.0f);
    float3 position = origin + ((float3(cell) + 0.5f.xxx) * spacing);
    Cell old;
    old.densityTemperatureVelocityXY = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(index * 32 + 0));
    old.velocityZMaterialXYZ = asfloat(_RESERVED_IDENTIFIER_FIXUP_226.Load4(index * 32 + 16));
    float3 oldVelocity = float3(old.densityTemperatureVelocityXY.zw, old.velocityZMaterialXYZ.x);
    float3 advected = position - (oldVelocity * dt);
    float3 rawAdvectedGrid = ((advected - origin) / spacing) - 0.5f.xxx;
    bool _RESERVED_IDENTIFIER_FIXUP_870 = any(bool3(rawAdvectedGrid.x < (-1.0f).xxx.x, rawAdvectedGrid.y < (-1.0f).xxx.y, rawAdvectedGrid.z < (-1.0f).xxx.z));
    bool _RESERVED_IDENTIFIER_FIXUP_879;
    if (!_RESERVED_IDENTIFIER_FIXUP_870)
    {
        float3 _958 = float3(dims);
        _RESERVED_IDENTIFIER_FIXUP_879 = any(bool3(rawAdvectedGrid.x > _958.x, rawAdvectedGrid.y > _958.y, rawAdvectedGrid.z > _958.z));
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_879 = _RESERVED_IDENTIFIER_FIXUP_870;
    }
    bool outsideGrid = _RESERVED_IDENTIFIER_FIXUP_879;
    float3 advectedGrid = clamp(rawAdvectedGrid, 0.0f.xxx, float3(dims) - 1.0f.xxx);
    float3 _RESERVED_IDENTIFIER_FIXUP_889;
    if (outsideGrid)
    {
        _RESERVED_IDENTIFIER_FIXUP_889 = advected;
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_889 = origin + ((advectedGrid + 0.5f.xxx) * spacing);
    }
    float3 sampledPosition = _RESERVED_IDENTIFIER_FIXUP_889;
    float3 param_9_1 = advected;
    Parameters param_10_1;
    param_10_1.originAndDt = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(0));
    param_10_1.extentAndTime = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(16));
    param_10_1.countsAndStyle = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(32));
    param_10_1.seedAndFlags = asfloat(_RESERVED_IDENTIFIER_FIXUP_662.Load4(48));
    uint3 param_11_1 = dims;
    float3 param_12_1 = spacing;
    float3 param_15 = param_9_1;
    Parameters param_16 = param_10_1;
    uint3 param_17 = param_11_1;
    float3 param_18 = param_12_1;
    Cell transported = sample_cell(param_15, param_16, param_17, param_18);
    float4 state0 = transported.densityTemperatureVelocityXY;
    float4 state1 = transported.velocityZMaterialXYZ;
    float density = max(0.0f, state0.x) * exp((-0.085000000894069671630859375f) * dt);
    float temperature = 293.149993896484375f + ((state0.y - 293.149993896484375f) * exp((-0.5f) * dt));
    float3 velocity = float3(state0.zw, state1.x) * exp((-0.37999999523162841796875f) * dt);
    float3 materialOffset = (state1.yzw + sampledPosition) - position;
    float horizontalEdgeDistance = min(min(position.x - origin.x, maximum.x - position.x), min(position.z - origin.z, maximum.z - position.z));
    float param_13_1 = 0.02500000037252902984619140625f;
    float param_14_1 = 1.25f;
    float param_15_1 = horizontalEdgeDistance;
    float param_16_1 = 0.02500000037252902984619140625f;
    float param_17_1 = 0.300000011920928955078125f;
    float param_18_1 = position.y - origin.y;
    float param_19 = 0.02500000037252902984619140625f;
    float param_20 = 1.35000002384185791015625f;
    float param_21 = maximum.y - position.y;
    float param_22 = param_13_1;
    float param_23 = param_14_1;
    float param_24 = param_15_1;
    float param_25 = param_16_1;
    float param_26 = param_17_1;
    float param_27 = param_18_1;
    float param_28 = param_19;
    float param_29 = param_20;
    float param_30 = param_21;
    float edgeFade = (smooth_volume(param_22, param_23, param_24) * smooth_volume(param_25, param_26, param_27)) * smooth_volume(param_28, param_29, param_30);
    density *= edgeFade;
    temperature = 293.149993896484375f + ((temperature - 293.149993896484375f) * edgeFade);
    float radial = length(float2(position.x - 0.0199999995529651641845703125f, position.z + 0.02999999932944774627685546875f));
    float crownDensity = 0.0f;
    float3 crownMaterial = position;
    float param_22_1 = 0.7200000286102294921875f;
    float param_23_1 = 1.0499999523162841796875f;
    float param_24_1 = time;
    float param_31 = param_22_1;
    float param_32 = param_23_1;
    float param_33 = param_24_1;
    float crownGrowth = smooth_volume(param_31, param_32, param_33);
    float param_25_1 = 3.849999904632568359375f;
    float param_26_1 = 4.44999980926513671875f;
    float param_27_1 = time;
    float param_34 = param_25_1;
    float param_35 = param_26_1;
    float param_36 = param_27_1;
    float crownSourceFade = 1.0f - smooth_volume(param_34, param_35, param_36);
    float param_28_1 = 2.349999904632568359375f;
    float param_29_1 = 3.349999904632568359375f;
    float param_30_1 = time;
    float param_37 = param_28_1;
    float param_38 = param_29_1;
    float param_39 = param_30_1;
    float lateCrownFeed = 1.0f - (0.550000011920928955078125f * smooth_volume(param_37, param_38, param_39));
    bool _RESERVED_IDENTIFIER_FIXUP_1070 = style != 2u;
    bool _RESERVED_IDENTIFIER_FIXUP_1078;
    if (_RESERVED_IDENTIFIER_FIXUP_1070)
    {
        _RESERVED_IDENTIFIER_FIXUP_1078 = (crownGrowth * crownSourceFade) > 9.9999997473787516355514526367188e-05f;
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_1078 = _RESERVED_IDENTIFIER_FIXUP_1070;
    }
    bool _RESERVED_IDENTIFIER_FIXUP_1085;
    if (_RESERVED_IDENTIFIER_FIXUP_1078)
    {
        _RESERVED_IDENTIFIER_FIXUP_1085 = radial < (headRadius + 1.35000002384185791015625f);
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_1085 = _RESERVED_IDENTIFIER_FIXUP_1078;
    }
    bool _RESERVED_IDENTIFIER_FIXUP_1095;
    if (_RESERVED_IDENTIFIER_FIXUP_1085)
    {
        _RESERVED_IDENTIFIER_FIXUP_1095 = abs(position.y - headHeight) < 1.89999997615814208984375f;
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_1095 = _RESERVED_IDENTIFIER_FIXUP_1085;
    }
    if (_RESERVED_IDENTIFIER_FIXUP_1095)
    {
        float chartRadius = headRadius + 0.25f;
        float chartScale = clamp(0.180000007152557373046875f / chartRadius, 0.0f, 1.0f);
        float chartT = clamp(radial / chartRadius, 0.0f, 1.0f);
        float chartBlend = (chartT * chartT) * (3.0f - (2.0f * chartT));
        float mappedRadius = radial * (chartScale + ((1.0f - chartScale) * chartBlend));
        float radialMap = mappedRadius / (radial + 9.9999999747524270787835121154785e-07f);
        float2 chartXZ = float2(0.0199999995529651641845703125f, -0.02999999932944774627685546875f) + (float2(position.x - 0.0199999995529651641845703125f, position.z + 0.02999999932944774627685546875f) * radialMap);
        crownMaterial = float3(chartXZ.x, 0.519999980926513671875f + (position.y - headHeight), chartXZ.y);
        float param_31_1 = 0.0040000001899898052215576171875f;
        float param_32_1 = 0.04500000178813934326171875f;
        float param_33_1 = density;
        float param_40 = param_31_1;
        float param_41 = param_32_1;
        float param_42 = param_33_1;
        float inherit = smooth_volume(param_40, param_41, param_42);
        crownMaterial = lerp(crownMaterial, position + materialOffset, inherit.xxx);
        float3 param_34_1 = crownMaterial * float3(0.7200000286102294921875f, 0.579999983310699462890625f, 0.7200000286102294921875f);
        uint param_35_1 = seed ^ 900079405u;
        float3 param_43 = param_34_1;
        uint param_44 = param_35_1;
        float broadNoise = turbulence_volume(param_43, param_44);
        float3 param_36_1 = crownMaterial * float3(2.900000095367431640625f, 2.2000000476837158203125f, 3.2000000476837158203125f);
        uint param_37_1 = seed ^ 2654435769u;
        float3 param_45 = param_36_1;
        uint param_46 = param_37_1;
        float fineNoise = turbulence_volume(param_45, param_46);
        float radialWobble = (0.2199999988079071044921875f * (broadNoise - 0.5f)) + (0.100000001490116119384765625f * (fineNoise - 0.5f));
        float heightWobble = (0.4600000083446502685546875f * (broadNoise - 0.5f)) + (0.23999999463558197021484375f * (fineNoise - 0.5f));
        float crownRing = exp(-(((((radial - headRadius) - radialWobble) * ((radial - headRadius) - radialWobble)) / 0.10999999940395355224609375f) + ((((position.y - headHeight) - heightWobble) * ((position.y - headHeight) - heightWobble)) / 0.3400000035762786865234375f)));
        float normalizedRadius = radial / (headRadius + 0.119999997317790985107421875f);
        float param_38_1 = 0.0f;
        float param_39_1 = 1.0499999523162841796875f;
        float param_40_1 = normalizedRadius;
        float param_47 = param_38_1;
        float param_48 = param_39_1;
        float param_49 = param_40_1;
        float domeTopY = ((headHeight + heightWobble) + 0.100000001490116119384765625f) + (0.36000001430511474609375f * (1.0f - smooth_volume(param_47, param_48, param_49)));
        float crownTop = exp((((-2.2999999523162841796875f) * normalizedRadius) * normalizedRadius) - (((position.y - domeTopY) * (position.y - domeTopY)) / 0.17000000178813934326171875f));
        float lipR = radial - ((headRadius + 0.119999997317790985107421875f) + (0.64999997615814208984375f * radialWobble));
        float lipY = position.y - (((headHeight + heightWobble) - 0.300000011920928955078125f) - (0.119999997317790985107421875f * fineNoise));
        float lowerLip = exp(-(((lipR * lipR) / 0.119999997317790985107421875f) + ((lipY * lipY) / 0.1599999964237213134765625f)));
        float param_41_1 = 0.23999999463558197021484375f;
        float param_42_1 = 0.64999997615814208984375f;
        float param_43_1 = normalizedRadius;
        float param_50 = param_41_1;
        float param_51 = param_42_1;
        float param_52 = param_43_1;
        float central = 1.0f - smooth_volume(param_50, param_51, param_52);
        float roughness = clamp((0.7200000286102294921875f + (0.540000021457672119140625f * broadNoise)) + (0.3400000035762786865234375f * fineNoise), 0.37999999523162841796875f, 1.480000019073486328125f);
        float param_44_1 = headRadius + 1.019999980926513671875f;
        float param_45_1 = headRadius + 1.35000002384185791015625f;
        float param_46_1 = radial;
        float param_47_1 = 1.559999942779541015625f;
        float param_48_1 = 1.89999997615814208984375f;
        float param_49_1 = abs(position.y - headHeight);
        float param_53 = param_44_1;
        float param_54 = param_45_1;
        float param_55 = param_46_1;
        float param_56 = param_47_1;
        float param_57 = param_48_1;
        float param_58 = param_49_1;
        float sigmaFade = (1.0f - smooth_volume(param_53, param_54, param_55)) * (1.0f - smooth_volume(param_56, param_57, param_58));
        float azimuth = atan2(position.z + 0.02999999932944774627685546875f, position.x - 0.0199999995529651641845703125f);
        float lobes = 0.819999992847442626953125f + (0.180000007152557373046875f * (0.5f + (0.5f * cos((3.0f * azimuth) + 0.449999988079071044921875f))));
        float pulse = 0.300000011920928955078125f + (0.699999988079071044921875f * (0.5f + (0.5f * cos(((6.283185482025146484375f * time) / 0.62000000476837158203125f) + (2.0f * azimuth)))));
        crownDensity = (((((((((0.449999988079071044921875f * dt) * crownGrowth) * crownSourceFade) * lateCrownFeed) * (((0.87999999523162841796875f * crownRing) + ((0.14000000059604644775390625f + (0.3300000131130218505859375f * central)) * crownTop)) + (0.660000026226043701171875f * lowerLip))) * roughness) * edgeFade) * sigmaFade) * lobes) * pulse;
    }
    float stemX = (0.0199999995529651641845703125f + (0.115000002086162567138671875f * sin((1.35000002384185791015625f * position.y) - (0.439999997615814208984375f * time)))) + (0.0199999995529651641845703125f * sin(((3.099999904632568359375f * position.y) + (0.730000019073486328125f * time)) + 0.4000000059604644775390625f));
    float stemZ = ((-0.02999999932944774627685546875f) + (0.085000000894069671630859375f * sin(((1.61000001430511474609375f * position.y) + (0.37000000476837158203125f * time)) + 1.10000002384185791015625f))) + (0.017999999225139617919921875f * sin((2.7000000476837158203125f * position.y) - (0.910000026226043701171875f * time)));
    float stemRadius = ((0.2700000107288360595703125f + (0.119999997317790985107421875f * exp(((-position.y) * position.y) / 0.180000007152557373046875f))) + (0.04500000178813934326171875f * sin((2.2999999523162841796875f * position.y) + (0.7200000286102294921875f * time)))) + (0.017999999225139617919921875f * sin(((4.099999904632568359375f * position.y) - (0.5299999713897705078125f * time)) + 0.800000011920928955078125f));
    float stemRadial = length(float2(position.x - stemX, position.z - stemZ));
    float _RESERVED_IDENTIFIER_FIXUP_1526;
    if (style == 2u)
    {
        _RESERVED_IDENTIFIER_FIXUP_1526 = 0.0f;
    }
    else
    {
        float _RESERVED_IDENTIFIER_FIXUP_1532;
        if (style == 1u)
        {
            float param_50_1 = 0.300000011920928955078125f;
            float param_51_1 = 0.550000011920928955078125f;
            float param_52_1 = time;
            float param_53_1 = 3.150000095367431640625f;
            float param_54_1 = 4.25f;
            float param_55_1 = time;
            float param_59 = param_50_1;
            float param_60 = param_51_1;
            float param_61 = param_52_1;
            float param_62 = param_53_1;
            float param_63 = param_54_1;
            float param_64 = param_55_1;
            _RESERVED_IDENTIFIER_FIXUP_1532 = smooth_volume(param_59, param_60, param_61) * (1.0f - smooth_volume(param_62, param_63, param_64));
        }
        else
        {
            float param_56_1 = 3.150000095367431640625f;
            float param_57_1 = 4.25f;
            float param_58_1 = time;
            float param_65 = param_56_1;
            float param_66 = param_57_1;
            float param_67 = param_58_1;
            _RESERVED_IDENTIFIER_FIXUP_1532 = 1.0f - smooth_volume(param_65, param_66, param_67);
        }
        _RESERVED_IDENTIFIER_FIXUP_1526 = _RESERVED_IDENTIFIER_FIXUP_1532;
    }
    float wakeFade = _RESERVED_IDENTIFIER_FIXUP_1526;
    float wake = 0.0f;
    bool _RESERVED_IDENTIFIER_FIXUP_1563 = (style != 2u) && (stemRadial < 0.819999992847442626953125f);
    bool _RESERVED_IDENTIFIER_FIXUP_1571;
    if (_RESERVED_IDENTIFIER_FIXUP_1563)
    {
        _RESERVED_IDENTIFIER_FIXUP_1571 = position.y < (headHeight - 0.119999997317790985107421875f);
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_1571 = _RESERVED_IDENTIFIER_FIXUP_1563;
    }
    if (_RESERVED_IDENTIFIER_FIXUP_1571)
    {
        float3 param_59_1 = float3((position.x - stemX) * 2.0f, position.y, (position.z - stemZ) * 2.0f);
        uint param_60_1 = seed;
        float3 param_68 = param_59_1;
        uint param_69 = param_60_1;
        float n = turbulence_volume(param_68, param_69);
        float param_61_1 = 0.07999999821186065673828125f;
        float param_62_1 = 0.449999988079071044921875f;
        float param_63_1 = position.y;
        float param_70 = param_61_1;
        float param_71 = param_62_1;
        float param_72 = param_63_1;
        float denom = 0.039999999105930328369140625f + (0.01200000010430812835693359375f * (1.0f - smooth_volume(param_70, param_71, param_72)));
        float param_64_1 = 0.02500000037252902984619140625f;
        float param_65_1 = 0.085000000894069671630859375f;
        float param_66_1 = position.y;
        float param_67_1 = headHeight - 0.449999988079071044921875f;
        float param_68_1 = headHeight - 0.1599999964237213134765625f;
        float param_69_1 = position.y;
        float param_73 = param_64_1;
        float param_74 = param_65_1;
        float param_75 = param_66_1;
        float param_76 = param_67_1;
        float param_77 = param_68_1;
        float param_78 = param_69_1;
        wake = ((((((0.319999992847442626953125f + (0.20000000298023223876953125f * n)) * dt) * wakeFade) * exp(((-stemRadial) * stemRadial) / denom)) * smooth_volume(param_73, param_74, param_75)) * (1.0f - smooth_volume(param_76, param_77, param_78))) * edgeFade;
    }
    float styleDensity = 0.0f;
    float styleHeat = 0.0f;
    float3 styleMomentum = 0.0f.xxx;
    if (style == 1u)
    {
        float phaseSeed = float(seed & 255u) * 0.02454369328916072845458984375f;
        bool _RESERVED_IDENTIFIER_FIXUP_1692;
        for (uint i = 0u; i < 6u; i++)
        {
            float age = effectTime - _1891[i];
            bool _RESERVED_IDENTIFIER_FIXUP_1677 = age < 0.0f;
            if (!_RESERVED_IDENTIFIER_FIXUP_1677)
            {
                _RESERVED_IDENTIFIER_FIXUP_1692 = age > _1911[i];
            }
            else
            {
                _RESERVED_IDENTIFIER_FIXUP_1692 = _RESERVED_IDENTIFIER_FIXUP_1677;
            }
            if (_RESERVED_IDENTIFIER_FIXUP_1692)
            {
                continue;
            }
            float progress = clamp(age / _1911[i], 0.0f, 1.0f);
            float phase = phaseSeed + (0.730000019073486328125f * float(i));
            float angle = _1942[i] + (0.0350000001490116119384765625f * sin((1.7999999523162841796875f * age) + phase));
            float dx = cos(angle);
            float dz = sin(angle);
            float dist = 0.1599999964237213134765625f + (_1969[i] * progress);
            float wave = (0.14000000059604644775390625f * sin((3.400000095367431640625f * progress) + phase)) + (0.070000000298023223876953125f * sin((7.19999980926513671875f * progress) + (0.60000002384185791015625f * phase)));
            uint emitterSeed = seed ^ (2654435769u + (2246822507u * i));
            float3 param_70_1 = float3((dx * dist) * 0.730000019073486328125f, 0.519999980926513671875f + (_2012[i] * dist), ((-dz) * dist) * 0.730000019073486328125f);
            uint param_71_1 = emitterSeed;
            float3 param_79 = param_70_1;
            uint param_80 = param_71_1;
            float correlated = turbulence_volume(param_79, param_80);
            float lateral = wave + ((0.119999997317790985107421875f * (correlated - 0.5f)) * progress);
            float3 center = float3((0.0199999995529651641845703125f + (dx * dist)) - (dz * lateral), (((0.519999980926513671875f + (_2012[i] * dist)) + (0.10999999940395355224609375f * progress)) + wave) + ((0.054999999701976776123046875f * (correlated - 0.5f)) * progress), ((-0.02999999932944774627685546875f) + (dz * dist)) + (dx * lateral));
            float width = (0.12999999523162841796875f - (0.054999999701976776123046875f * progress)) * (0.87999999523162841796875f + (0.23999999463558197021484375f * correlated));
            float param_72_1 = 0.0f;
            float param_73_1 = 0.054999999701976776123046875f;
            float param_74_1 = age;
            float param_75_1 = _1911[i] - 0.10999999940395355224609375f;
            float param_76_1 = _1911[i];
            float param_77_1 = age;
            float param_81 = param_72_1;
            float param_82 = param_73_1;
            float param_83 = param_74_1;
            float param_84 = param_75_1;
            float param_85 = param_76_1;
            float param_86 = param_77_1;
            float timing = smooth_volume(param_81, param_82, param_83) * (1.0f - smooth_volume(param_84, param_85, param_86));
            float variation = 0.85000002384185791015625f + (0.1500000059604644775390625f * sin(phase * 1.37000000476837158203125f));
            float rate = ((1.35000002384185791015625f * dt) * timing) * variation;
            float d = rate * exp((-dot((position - center) * float3(1.0f, 0.89442718029022216796875f, 1.0f), (position - center) * float3(1.0f, 0.89442718029022216796875f, 1.0f))) / (width * width));
            float3 emitterVelocity = float3(((dx * _1969[i]) / _1911[i]) - (dz * (0.2199999988079071044921875f + (0.119999997317790985107421875f * progress))), (((_2012[i] * _1969[i]) / _1911[i]) + 0.10999999940395355224609375f) + (0.100000001490116119384765625f * (correlated - 0.5f)), ((dz * _1969[i]) / _1911[i]) + (dx * (0.2199999988079071044921875f + (0.119999997317790985107421875f * progress))));
            styleDensity += d;
            styleHeat += (d * 500.0f);
            styleMomentum += (emitterVelocity * d);
        }
        bool _RESERVED_IDENTIFIER_FIXUP_2019;
        float _RESERVED_IDENTIFIER_FIXUP_2208;
        for (uint i_1 = 0u; i_1 < 6u; i_1++)
        {
            float age_1 = effectTime - _2243[i_1];
            bool _RESERVED_IDENTIFIER_FIXUP_2007 = age_1 < 0.0f;
            if (!_RESERVED_IDENTIFIER_FIXUP_2007)
            {
                _RESERVED_IDENTIFIER_FIXUP_2019 = age_1 > _2259[i_1];
            }
            else
            {
                _RESERVED_IDENTIFIER_FIXUP_2019 = _RESERVED_IDENTIFIER_FIXUP_2007;
            }
            if (_RESERVED_IDENTIFIER_FIXUP_2019)
            {
                continue;
            }
            float param_78_1 = 0.0f;
            float param_79_1 = _2259[i_1];
            float param_80_1 = age_1;
            float param_87 = param_78_1;
            float param_88 = param_79_1;
            float param_89 = param_80_1;
            float progress_1 = smooth_volume(param_87, param_88, param_89);
            float phase_1 = phaseSeed + (0.829999983310699462890625f * float(i_1));
            float angle_1 = _2298[i_1] + (0.070000000298023223876953125f * sin((2.599999904632568359375f * age_1) + phase_1));
            float radius = 0.119999997317790985107421875f + (0.4699999988079071044921875f * progress_1);
            float height = ((0.519999980926513671875f + (0.300000011920928955078125f * progress_1)) + (0.14000000059604644775390625f * float(i_1 % 3u))) + (0.070000000298023223876953125f * sin((3.0f * age_1) + phase_1));
            float3 center_1 = float3(0.0199999995529651641845703125f + (radius * cos(angle_1)), height, (-0.02999999932944774627685546875f) + (radius * sin(angle_1)));
            float horizontal = 0.180000007152557373046875f + (0.119999997317790985107421875f * progress_1);
            float vertical = 0.2199999988079071044921875f + (0.180000007152557373046875f * progress_1);
            float dx_1 = position.x - center_1.x;
            float dy = position.y - center_1.y;
            float dz_1 = position.z - center_1.z;
            float bias = 1.0f + ((0.100000001490116119384765625f * dx_1) / (length(float2(dx_1, dz_1)) + 0.07999999821186065673828125f));
            float shape = ((((dx_1 * dx_1) + (dz_1 * dz_1)) / (horizontal * horizontal)) * bias) + ((dy * dy) / (vertical * vertical));
            float param_81_1 = 0.0f;
            float param_82_1 = 0.0900000035762786865234375f;
            float param_83_1 = age_1;
            float param_84_1 = _2259[i_1] - 0.100000001490116119384765625f;
            float param_85_1 = _2259[i_1];
            float param_86_1 = age_1;
            float param_90 = param_81_1;
            float param_91 = param_82_1;
            float param_92 = param_83_1;
            float param_93 = param_84_1;
            float param_94 = param_85_1;
            float param_95 = param_86_1;
            float timing_1 = smooth_volume(param_90, param_91, param_92) * (1.0f - smooth_volume(param_93, param_94, param_95));
            float variation_1 = 0.839999973773956298828125f + (0.1599999964237213134765625f * sin(phase_1 * 1.230000019073486328125f));
            bool hot = ((i_1 == 0u) || (i_1 == 2u)) || (i_1 == 4u);
            float rate_1 = (((hot ? 2.5499999523162841796875f : 1.25f) * dt) * timing_1) * variation_1;
            float d_1 = rate_1 * exp(-shape);
            if (hot)
            {
                _RESERVED_IDENTIFIER_FIXUP_2208 = 2450.0f;
            }
            else
            {
                _RESERVED_IDENTIFIER_FIXUP_2208 = 580.0f + (95.0f * float(i_1 % 3u));
            }
            float heat = _RESERVED_IDENTIFIER_FIXUP_2208;
            styleDensity += d_1;
            styleHeat += (d_1 * heat);
            styleMomentum += (float3(0.579999983310699462890625f * cos(angle_1), 0.519999980926513671875f + (0.119999997317790985107421875f * float(i_1 % 2u)), 0.579999983310699462890625f * sin(angle_1)) * d_1);
        }
    }
    else
    {
        if (style == 2u)
        {
            float phaseSeed_1 = float(seed & 255u) * 0.02454369328916072845458984375f;
            bool _RESERVED_IDENTIFIER_FIXUP_2293;
            for (uint i_2 = 0u; i_2 < 7u; i_2++)
            {
                float age_2 = effectTime - _2538[i_2];
                bool _RESERVED_IDENTIFIER_FIXUP_2280 = age_2 < 0.0f;
                if (!_RESERVED_IDENTIFIER_FIXUP_2280)
                {
                    _RESERVED_IDENTIFIER_FIXUP_2293 = age_2 > _2556[i_2];
                }
                else
                {
                    _RESERVED_IDENTIFIER_FIXUP_2293 = _RESERVED_IDENTIFIER_FIXUP_2280;
                }
                if (_RESERVED_IDENTIFIER_FIXUP_2293)
                {
                    continue;
                }
                float param_87_1 = 0.0f;
                float param_88_1 = _2556[i_2];
                float param_89_1 = age_2;
                float param_96 = param_87_1;
                float param_97 = param_88_1;
                float param_98 = param_89_1;
                float progress_2 = smooth_volume(param_96, param_97, param_98);
                float phase_2 = phaseSeed_1 + (0.910000026226043701171875f * float(i_2));
                float angle_2 = _2597[i_2] + (0.04500000178813934326171875f * sin((2.2999999523162841796875f * age_2) + phase_2));
                float radius_1 = _2614[i_2] + (0.1599999964237213134765625f * progress_2);
                float sway = 0.07999999821186065673828125f * sin((3.2999999523162841796875f * age_2) + phase_2);
                float3 center_2 = float3((0.0199999995529651641845703125f + (cos(angle_2) * radius_1)) - (sin(angle_2) * sway), (_2645[i_2] + (0.310000002384185791015625f * progress_2)) + sway, ((-0.02999999932944774627685546875f) + (sin(angle_2) * radius_1)) + (cos(angle_2) * sway));
                float width_1 = 0.23999999463558197021484375f + (0.119999997317790985107421875f * progress_2);
                float3 delta = position - center_2;
                float shape_1 = (((delta.x * delta.x) + ((1.12000000476837158203125f * delta.z) * delta.z)) + ((1.5499999523162841796875f * delta.y) * delta.y)) / (width_1 * width_1);
                float param_90_1 = 0.0f;
                float param_91_1 = 0.07999999821186065673828125f;
                float param_92_1 = age_2;
                float param_93_1 = _2556[i_2] - 0.119999997317790985107421875f;
                float param_94_1 = _2556[i_2];
                float param_95_1 = age_2;
                float param_99 = param_90_1;
                float param_100 = param_91_1;
                float param_101 = param_92_1;
                float param_102 = param_93_1;
                float param_103 = param_94_1;
                float param_104 = param_95_1;
                float timing_2 = smooth_volume(param_99, param_100, param_101) * (1.0f - smooth_volume(param_102, param_103, param_104));
                float variation_2 = 0.839999973773956298828125f + (0.1599999964237213134765625f * sin(phase_2 * 1.21000003814697265625f));
                float rolling = (((1.14999997615814208984375f * dt) * timing_2) * variation_2) * exp(-shape_1);
                float param_96_1 = 0.0f;
                float param_97_1 = 0.0500000007450580596923828125f;
                float param_98_1 = age_2;
                float param_99_1 = 0.20999999344348907470703125f;
                float param_100_1 = 0.2800000011920928955078125f;
                float param_101_1 = age_2;
                float param_105 = param_96_1;
                float param_106 = param_97_1;
                float param_107 = param_98_1;
                float param_108 = param_99_1;
                float param_109 = param_100_1;
                float param_110 = param_101_1;
                float hotTiming = smooth_volume(param_105, param_106, param_107) * (1.0f - smooth_volume(param_108, param_109, param_110));
                float hot_1 = (((5.0f * dt) * hotTiming) * variation_2) * exp((-4.19999980926513671875f) * shape_1);
                float d_2 = rolling + hot_1;
                styleDensity += d_2;
                styleHeat += ((rolling * (390.0f + (115.0f * float(i_2 % 3u)))) + (hot_1 * 2550.0f));
                styleMomentum += (float3(0.4199999868869781494140625f * cos(angle_2), 0.4000000059604644775390625f, 0.4199999868869781494140625f * sin(angle_2)) * d_2);
            }
        }
    }
    float added = (crownDensity + wake) + styleDensity;
    if (added > 1.0000000116860974230803549289703e-07f)
    {
        float mixed = density + added;
        float3 crownOffset = crownMaterial - position;
        float3 wakeOffset = float3(0.0199999995529651641845703125f + (position.x - stemX), position.y, (-0.02999999932944774627685546875f) + (position.z - stemZ)) - position;
        float3 sourceOffset = ((crownOffset * crownDensity) + (wakeOffset * wake)) / added.xxx;
        materialOffset = ((materialOffset * density) + (sourceOffset * added)) / mixed.xxx;
        float targetRatio = crownDensity / (added + 9.9999999747524270787835121154785e-07f);
        float targetRadial = 0.550000011920928955078125f * max(0.0f, targetRatio);
        float3 baseMomentum = float3(((position.x - 0.0199999995529651641845703125f) / (radial + 0.001000000047497451305389404296875f)) * targetRadial, (0.180000007152557373046875f * targetRatio) + ((0.07999999821186065673828125f * wake) / (added + 9.9999999747524270787835121154785e-07f)), ((position.z + 0.02999999932944774627685546875f) / (radial + 0.001000000047497451305389404296875f)) * targetRadial) * added;
        float param_102_1 = 0.3499999940395355224609375f;
        float param_103_1 = 1.39999997615814208984375f;
        float param_104_1 = time;
        float param_111 = param_102_1;
        float param_112 = param_103_1;
        float param_113 = param_104_1;
        float crownTemperature = 730.0f + (920.0f * (1.0f - smooth_volume(param_111, param_112, param_113)));
        float sourceHeat = ((crownTemperature * crownDensity) + (460.0f * wake)) + styleHeat;
        temperature = ((temperature * density) + sourceHeat) / mixed;
        velocity = (((velocity * density) + baseMomentum) + styleMomentum) / mixed.xxx;
        density = mixed;
    }
    if (density > 9.9999997473787516355514526367188e-06f)
    {
        float param_105_1 = headHeight - 0.89999997615814208984375f;
        float param_106_1 = headHeight - 0.319999992847442626953125f;
        float param_107_1 = position.y;
        float param_114 = param_105_1;
        float param_115 = param_106_1;
        float param_116 = param_107_1;
        float below = 1.0f - smooth_volume(param_114, param_115, param_116);
        float param_108_1 = stemRadius + 0.039999999105930328369140625f;
        float param_109_1 = stemRadius + 0.3400000035762786865234375f;
        float param_110_1 = stemRadial;
        float param_117 = param_108_1;
        float param_118 = param_109_1;
        float param_119 = param_110_1;
        float outside = smooth_volume(param_117, param_118, param_119);
        float param_111_1 = 650.0f;
        float param_112_1 = 1250.0f;
        float param_113_1 = temperature;
        float param_120 = param_111_1;
        float param_121 = param_112_1;
        float param_122 = param_113_1;
        float spent = 1.0f - smooth_volume(param_120, param_121, param_122);
        density *= exp(((((-1.4500000476837158203125f) * below) * outside) * spent) * dt);
    }
    float tempExcess = max(temperature - 293.149993896484375f, 0.0f);
    velocity.y += (min(0.37999999523162841796875f, tempExcess * 0.00025000001187436282634735107421875f) * dt);
    if (density > 0.006000000052154064178466796875f)
    {
        float centerX = (0.2800000011920928955078125f * sin((1.12999999523162841796875f * position.y) - (0.839999973773956298828125f * time))) + (0.07999999821186065673828125f * sin(((2.7000000476837158203125f * position.y) - (1.60000002384185791015625f * time)) + 0.5f));
        float centerZ = (0.2199999988079071044921875f * sin(((1.40999996662139892578125f * position.y) + (0.689999997615814208984375f * time)) + 0.699999988079071044921875f)) + (0.0599999986588954925537109375f * sin((2.2999999523162841796875f * position.y) - (1.2000000476837158203125f * time)));
        float2 radiusXZ = float2(position.x - centerX, position.z - centerZ);
        float radiusSquared = dot(radiusXZ, radiusXZ);
        float param_114_1 = 0.0040000001899898052215576171875f;
        float param_115_1 = 0.054999999701976776123046875f;
        float param_116_1 = density;
        float param_123 = param_114_1;
        float param_124 = param_115_1;
        float param_125 = param_116_1;
        float cloudWeight = smooth_volume(param_123, param_124, param_125);
        float signedSpin = 1.0f + (0.449999988079071044921875f * sin((2.2000000476837158203125f * position.y) + time));
        float spin = ((signedSpin * 0.4799999892711639404296875f) * exp((-radiusSquared) / 0.2800000011920928955078125f)) * cloudWeight;
        velocity.x -= ((radiusXZ.y * spin) * dt);
        velocity.z += ((radiusXZ.x * spin) * dt);
        velocity.x += (((0.07999999821186065673828125f * sin(((3.2999999523162841796875f * position.y) + time) + position.z)) * cloudWeight) * dt);
        velocity.z += (((0.070000000298023223876953125f * sin(((2.7999999523162841796875f * position.y) - (0.769999980926513671875f * time)) + position.x)) * cloudWeight) * dt);
        float param_117_1 = headHeight - 0.3499999940395355224609375f;
        float param_118_1 = headHeight + 0.0500000007450580596923828125f;
        float param_119_1 = position.y;
        float param_126 = param_117_1;
        float param_127 = param_118_1;
        float param_128 = param_119_1;
        float central_1 = (exp((-radiusSquared) / 0.07999999821186065673828125f) * (1.0f - smooth_volume(param_126, param_127, param_128))) * cloudWeight;
        velocity.y -= (((clamp(velocity.y - 0.64999997615814208984375f, 0.0f, 1.7999999523162841796875f) * 1.60000002384185791015625f) * central_1) * dt);
    }
    bool _RESERVED_IDENTIFIER_FIXUP_2903 = (circulationWindow > 0.0f) && (radial < headRadius);
    bool _RESERVED_IDENTIFIER_FIXUP_2911;
    if (_RESERVED_IDENTIFIER_FIXUP_2903)
    {
        _RESERVED_IDENTIFIER_FIXUP_2911 = position.y > (headHeight - 0.449999988079071044921875f);
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_2911 = _RESERVED_IDENTIFIER_FIXUP_2903;
    }
    bool _RESERVED_IDENTIFIER_FIXUP_2919;
    if (_RESERVED_IDENTIFIER_FIXUP_2911)
    {
        _RESERVED_IDENTIFIER_FIXUP_2919 = position.y < (headHeight + 0.930000007152557373046875f);
    }
    else
    {
        _RESERVED_IDENTIFIER_FIXUP_2919 = _RESERVED_IDENTIFIER_FIXUP_2911;
    }
    if (_RESERVED_IDENTIFIER_FIXUP_2919)
    {
        float capY = position.y - headHeight;
        float param_120_1 = 0.20000000298023223876953125f;
        float param_121_1 = 0.589999973773956298828125f;
        float param_122_1 = radial / headRadius;
        float param_123_1 = -0.449999988079071044921875f;
        float param_124_1 = 0.0500000007450580596923828125f;
        float param_125_1 = capY;
        float param_126_1 = 0.5099999904632568359375f;
        float param_127_1 = 0.930000007152557373046875f;
        float param_128_1 = capY;
        float param_129 = param_120_1;
        float param_130 = param_121_1;
        float param_131 = param_122_1;
        float param_132 = param_123_1;
        float param_133 = param_124_1;
        float param_134 = param_125_1;
        float param_135 = param_126_1;
        float param_136 = param_127_1;
        float param_137 = param_128_1;
        float canopy = ((1.0f - smooth_volume(param_129, param_130, param_131)) * smooth_volume(param_132, param_133, param_134)) * (1.0f - smooth_volume(param_135, param_136, param_137));
        float blend = 1.0f - exp((((-8.0f) * canopy) * circulationWindow) * dt);
        velocity.y = lerp(velocity.y, headRiseSpeed + 0.0599999986588954925537109375f, blend);
    }
    float crossR = (radial - headRadius) / 0.5f;
    float crossY = (position.y - headHeight) / 0.560000002384185791015625f;
    float crossDistance2 = (crossR * crossR) + (crossY * crossY);
    if ((crossDistance2 < 6.25f) && (circulationWindow > 0.0f))
    {
        float param_129_1 = 1.2000000476837158203125f;
        float param_130_1 = 3.7999999523162841796875f;
        float param_131_1 = crossDistance2;
        float param_132_1 = 0.23999999463558197021484375f;
        float param_133_1 = 0.569999992847442626953125f;
        float param_134_1 = radial;
        float param_138 = param_129_1;
        float param_139 = param_130_1;
        float param_140 = param_131_1;
        float param_141 = param_132_1;
        float param_142 = param_133_1;
        float param_143 = param_134_1;
        float envelope = (1.0f - smooth_volume(param_138, param_139, param_140)) * smooth_volume(param_141, param_142, param_143);
        float blend_1 = 1.0f - exp((((-15.0f) * circulationWindow) * envelope) * dt);
        float param_135_1 = 0.89999997615814208984375f;
        float param_136_1 = 2.7999999523162841796875f;
        float param_137_1 = crossDistance2;
        float param_144 = param_135_1;
        float param_145 = param_136_1;
        float param_146 = param_137_1;
        float spin_1 = 2.75f * (1.0f - (0.3499999940395355224609375f * smooth_volume(param_144, param_145, param_146)));
        float radialSpeed = headRadiusRate + ((0.5f * spin_1) * crossY);
        float param_138_1 = 0.0f;
        float param_139_1 = 0.2800000011920928955078125f;
        float param_140_1 = radial;
        float param_147 = param_138_1;
        float param_148 = param_139_1;
        float param_149 = param_140_1;
        float horizontal_1 = (radialSpeed * smooth_volume(param_147, param_148, param_149)) / max(0.001000000047497451305389404296875f, radial);
        float vertical_1 = headRiseSpeed - ((0.560000002384185791015625f * spin_1) * crossR);
        velocity.x = lerp(velocity.x, (position.x - 0.0199999995529651641845703125f) * horizontal_1, blend_1);
        velocity.y = lerp(velocity.y, vertical_1, blend_1);
        velocity.z = lerp(velocity.z, (position.z + 0.02999999932944774627685546875f) * horizontal_1, blend_1);
    }
    float speedSquared = dot(velocity, velocity);
    if (speedSquared > 576.0f)
    {
        velocity *= (24.0f / sqrt(speedSquared));
    }
    _RESERVED_IDENTIFIER_FIXUP_3101.Store4(index * 32 + 0, asuint(float4(max(0.0f, density), max(293.149993896484375f, temperature), velocity.xy)));
    _RESERVED_IDENTIFIER_FIXUP_3101.Store4(index * 32 + 16, asuint(float4(velocity.z, materialOffset)));
}

[numthreads(64, 1, 1)]
void fluid_smoke_volume_step(SPIRV_Cross_Input stage_input)
{
    gl_GlobalInvocationID = stage_input.gl_GlobalInvocationID;
    fluid_smoke_volume_step_inner();
}
