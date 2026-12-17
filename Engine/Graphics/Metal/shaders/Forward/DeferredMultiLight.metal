#pragma clang diagnostic ignored "-Wmissing-prototypes"

#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;

struct _6
{
    float4x4 _m0;
    float4x4 _m1;
    float4x4 _m2;
};

struct _12
{
    float4 _m0[15];
    float4 _m1;
    float4x4 _m2[4];
    float4 _m3;
    float4 _m4;
};

struct _13
{
    float4x4 _m0[4];
    float4 _m1;
    float4 _m2;
    float4 _m3;
};

struct _15
{
    float4 _m0;
    float4 _m1;
    float4 _m2;
    float4 _m3;
    float4 _m4;
    float4 _m5;
    float4 _m6;
    float _m7;
    int _m8;
    int _m9;
    float _m10;
    float4x4 _m11;
};

struct _20
{
    uint4 _m0;
    _13 _m1[4];
    _15 _m2[128];
};

struct _30
{
    _6 _m0;
};

struct _33
{
    _12 _m0;
};

struct _50
{
    _20 _m0;
};

struct DeferredMultiLight_out
{
    float4 m_286 [[color(0)]];
};

static inline __attribute__((always_inline))
float _54(float3 _53, constant _33& _32, depth2d<float> _41)
{
    int _83 = -1;
    bool _77 = false;
    float _81 = 0.0;
    bool _74 = false;
    bool _79 = false;
    uint2 _156 = uint2(4294967295u);
    uint2 _177 = uint2(4294967295u);
    float4 _94 = _32._m0._m2[0u] * float4(_53, 1.0);
    float3 _98 = _94.xyz / float3(_94.w);
    float2 _109 = (float2(_98.x, _98.y * _32._m0._m3.w) * 0.5) + float2(0.5);
    if (!any(_109 < float2(0.0)))
    {
        _74 = any(_109 >= float2(1.0));
    }
    else
    {
        _74 = true;
    }
    if (!_74)
    {
        _77 = _98.z < 0.0;
    }
    else
    {
        _77 = true;
    }
    if (!_77)
    {
        _79 = _98.z > 1.0;
    }
    else
    {
        _79 = true;
    }
    if (_79)
    {
        return 1.0;
    }
    int2 _138 = int2(uint2(_41.get_width(0u), _41.get_height(0u)));
    int2 _146 = int2(fast::clamp(_109 * float2(_138), float2(-2147483648.0), float2(2147483520.0)));
    for (;;)
    {
        if (all(uint2(0u) == _156))
        {
            break;
        }
        _156 -= uint2(uint(_156.y == 0u), 1u);
        if (!(_83 <= 1))
        {
            break;
        }
        int _85 = -1;
        for (;;)
        {
            if (all(uint2(0u) == _177))
            {
                break;
            }
            _177 -= uint2(uint(_177.y == 0u), 1u);
            if (!(_85 <= 1))
            {
                break;
            }
            _81 += float((_98.z - 0.006000000052154064178466796875) <= float4(_41.read(uint2(min(max((_146 + int2(_85, _83)), int2(0)), (_138 - int2(1)))), 0)).x);
            _85++;
            continue;
        }
        _83++;
        continue;
    }
    return _81 / 9.0;
}

static inline __attribute__((always_inline))
float3 _222(float3 _216, float3 _217, float3 _218, float3 _219, float _220, float _221)
{
    float _236 = fast::clamp(dot(_216, _218), 0.0, 1.0);
    float3 _240 = fast::normalize(_218 + _217);
    float _242 = fast::max(powr(_220, 4.0), 9.9999997473787516355514526367188e-05);
    float _244 = fast::clamp(dot(_216, _240), 0.0, 1.0);
    float3 _245 = mix(float3(0.039999999105930328369140625), _219, float3(_221));
    float3 _253 = _245 + ((float3(1.0) - _245) * powr(1.0 - fast::clamp(dot(_217, _240), 0.0, 1.0), 5.0));
    float _257 = ((_244 * _244) * (_242 - 1.0)) + 1.0;
    float _261 = ((_220 + 1.0) * (_220 + 1.0)) / 8.0;
    return ((((float3(1.0) - _253) * (1.0 - _221)) * _219) + (_253 * (_242 / fast::max((((4.0 * _257) * _257) * ((fast::max(dot(_216, _217), 0.001000000047497451305389404296875) * (1.0 - _261)) + _261)) * ((_236 * (1.0 - _261)) + _261), 9.9999997473787516355514526367188e-06)))) * (_236 / 3.1415927410125732421875);
}

fragment DeferredMultiLight_out DeferredMultiLight(constant _30& _29 [[buffer(0)]], constant _33& _32 [[buffer(1)]], constant _50& _49 [[buffer(13)]], texture2d<float> _35 [[texture(2)]], texture2d<float> _37 [[texture(3)]], texture2d<float> _38 [[texture(4)]], depth2d<float> _39 [[texture(5)]], depth2d<float> _41 [[texture(6)]], texturecube<float> _42 [[texture(8)]], texturecube<float> _44 [[texture(9)]], texture2d<float> _45 [[texture(10)]], sampler _46 [[sampler(11)]], sampler _48 [[sampler(12)]], float4 gl_FragCoord [[position]])
{
    float _322 = 0.0;
    uint _317 = 0u;
    bool _326 = false;
    uint _321 = 0u;
    float3 _314 = float3(0.0);
    bool _324 = false;
    float _319 = 0.0;
    uint2 _439 = uint2(4294967295u);
    uint2 _491 = uint2(4294967295u);
    DeferredMultiLight_out out = {};
    int2 _331 = int2(fast::clamp(gl_FragCoord.xy, float2(-2147483648.0), float2(2147483520.0)));
    float4 _332 = float4(_39.read(uint2(_331), 0));
    float _333 = _332.x;
    if (_333 >= 1.0)
    {
        out.m_286 = float4(0.0, 0.0, 0.0, 1.0);
        return out;
    }
    float4 _350 = _29._m0._m1 * float4((((gl_FragCoord.xy / float2(uint2(_39.get_width(0u), _39.get_height(0u)))) * 2.0) - float2(1.0)) * float2(1.0, _32._m0._m3.w), _333, 1.0);
    float3 _354 = _350.xyz / float3(_350.w);
    float3 _359 = fast::normalize(_32._m0._m1.xyz - _354);
    float4 _360 = _37.read(uint2(_331), 0);
    float3 _364 = fast::normalize((_360.xyz * 2.0) - float3(1.0));
    float3 _366 = _35.read(uint2(_331), 0).xyz;
    float3 _368 = _38.read(uint2(_331), 0).xyz;
    float _370 = fast::max(_368.y, 0.04500000178813934326171875);
    _314 = ((_366 * _32._m0._m4.xyz) * _32._m0._m4.w) * _368.x;
    if (_49._m0._m0.z != 0u)
    {
        float _388 = fast::clamp(dot(_364, _359), 0.0, 1.0);
        float3 _390 = mix(float3(0.039999999105930328369140625), _366, float3(_368.z));
        float3 _399 = _390 + ((fast::max(float3(1.0 - _370), _390) - _390) * powr(1.0 - _388, 5.0));
        float2 _421 = _45.sample(_48, float2(_388, _370), level(0.0)).xy;
        _314 += ((((((float3(1.0) - _399) * (1.0 - _368.z)) * _366) * _42.sample(_46, _364, level(0.0)).xyz) + (_44.sample(_46, reflect(-_359, _364), level(_370 * float(uint(_44.get_num_mip_levels()) - 1u))).xyz * ((_399 * _421.x) + float3(_421.y)))) * _368.x);
    }
    for (;;)
    {
        if (all(uint2(0u) == _439))
        {
            break;
        }
        _439 -= uint2(uint(_439.y == 0u), 1u);
        if (!(_317 < min(4u, _49._m0._m0.x)))
        {
            break;
        }
        _319 = 1.0;
        if (_317 == 0u)
        {
            _319 = _54(_354, _32, _41);
        }
        _314 += (((_222(_364, _359, -fast::normalize(_49._m0._m1[_317]._m2.xyz), _366, _370, _368.z) * _49._m0._m1[_317]._m3.xyz) * _49._m0._m1[_317]._m2.w) * _319);
        _317++;
        continue;
    }
    for (;;)
    {
        if (all(uint2(0u) == _491))
        {
            break;
        }
        _491 -= uint2(uint(_491.y == 0u), 1u);
        if (!(_321 < min(128u, _49._m0._m0.y)))
        {
            break;
        }
        uint _512 = _321;
        float3 _518 = _49._m0._m2[_512]._m0.xyz - _354;
        float _519 = length(_518);
        float3 _522 = _518 / float3(fast::max(_519, 9.9999997473787516355514526367188e-05));
        float _526 = dot(_49._m0._m2[_512]._m2.xyz, -_522);
        _322 = 0.0;
        if (_49._m0._m2[_512]._m10 > 0.5)
        {
            if (!(_519 <= 9.9999999747524270787835121154785e-07))
            {
                if (_49._m0._m2[_512]._m3.x > 0.0)
                {
                    _326 = _519 >= _49._m0._m2[_512]._m3.x;
                }
                else
                {
                    _326 = false;
                }
                _324 = _326;
            }
            else
            {
                _324 = true;
            }
            if (_324)
            {
                uint _627 = _321;
                _321 = _627 + 1u;
                continue;
            }
            _322 = 1.0 / fast::max(_519 * _519, 9.9999997473787516355514526367188e-05);
            if (_49._m0._m2[_512]._m3.x > 0.0)
            {
                _322 *= (1.0 - smoothstep(0.800000011920928955078125, 1.0, _519 / _49._m0._m2[_512]._m3.x));
            }
            if (_49._m0._m2[_512]._m8 == 2)
            {
                if (_49._m0._m2[_512]._m7 == _49._m0._m2[_512]._m5.x)
                {
                    _322 *= step(_49._m0._m2[_512]._m7, _526);
                }
                else
                {
                    _322 *= smoothstep(_49._m0._m2[_512]._m5.x, _49._m0._m2[_512]._m7, _526);
                }
            }
        }
        else
        {
            _322 = fast::clamp(1.0 - (_519 / fast::max(_49._m0._m2[_512]._m3.x, 9.9999997473787516355514526367188e-05)), 0.0, 1.0);
            _322 *= _322;
            if (_49._m0._m2[_512]._m8 == 2)
            {
                _322 *= fast::clamp((_526 - _49._m0._m2[_512]._m5.x) / fast::max(_49._m0._m2[_512]._m7 - _49._m0._m2[_512]._m5.x, 9.9999997473787516355514526367188e-06), 0.0, 1.0);
            }
        }
        if (_322 > 0.0)
        {
            _314 += (((_222(_364, _359, _522, _366, _370, _368.z) * _49._m0._m2[_512]._m4.xyz) * _49._m0._m2[_512]._m1.x) * _322);
        }
        uint _627 = _321;
        _321 = _627 + 1u;
        continue;
    }
    out.m_286 = float4(_314 + (_366 * (3.0 * fast::clamp(1.0 - _360.w, 0.0, 1.0))), 1.0);
    return out;
}
