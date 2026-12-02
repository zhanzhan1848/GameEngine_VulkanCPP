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

struct _28
{
    _6 _m0;
};

struct _31
{
    _12 _m0;
};

struct _41
{
    _20 _m0;
};

struct DeferredMultiLight_out
{
    float4 m_277 [[color(0)]];
};

static inline __attribute__((always_inline))
float _45(float3 _44, constant _31& _30, depth2d<float> _39)
{
    int _74 = -1;
    bool _68 = false;
    float _72 = 0.0;
    bool _65 = false;
    bool _70 = false;
    uint2 _147 = uint2(4294967295u);
    uint2 _168 = uint2(4294967295u);
    float4 _85 = _30._m0._m2[0u] * float4(_44, 1.0);
    float3 _89 = _85.xyz / float3(_85.w);
    float2 _100 = (float2(_89.x, _89.y * _30._m0._m3.w) * 0.5) + float2(0.5);
    if (!any(_100 < float2(0.0)))
    {
        _65 = any(_100 >= float2(1.0));
    }
    else
    {
        _65 = true;
    }
    if (!_65)
    {
        _68 = _89.z < 0.0;
    }
    else
    {
        _68 = true;
    }
    if (!_68)
    {
        _70 = _89.z > 1.0;
    }
    else
    {
        _70 = true;
    }
    if (_70)
    {
        return 1.0;
    }
    int2 _129 = int2(uint2(_39.get_width(0u), _39.get_height(0u)));
    int2 _137 = int2(fast::clamp(_100 * float2(_129), float2(-2147483648.0), float2(2147483520.0)));
    for (;;)
    {
        if (all(uint2(0u) == _147))
        {
            break;
        }
        _147 -= uint2(uint(_147.y == 0u), 1u);
        if (!(_74 <= 1))
        {
            break;
        }
        int _76 = -1;
        for (;;)
        {
            if (all(uint2(0u) == _168))
            {
                break;
            }
            _168 -= uint2(uint(_168.y == 0u), 1u);
            if (!(_76 <= 1))
            {
                break;
            }
            _72 += float((_89.z - 0.006000000052154064178466796875) <= float4(_39.read(uint2(min(max((_137 + int2(_76, _74)), int2(0)), (_129 - int2(1)))), 0)).x);
            _76++;
            continue;
        }
        _74++;
        continue;
    }
    return _72 / 9.0;
}

static inline __attribute__((always_inline))
float3 _213(float3 _207, float3 _208, float3 _209, float3 _210, float _211, float _212)
{
    float _227 = fast::clamp(dot(_207, _209), 0.0, 1.0);
    float3 _231 = fast::normalize(_209 + _208);
    float _233 = fast::max(powr(_211, 4.0), 9.9999997473787516355514526367188e-05);
    float _235 = fast::clamp(dot(_207, _231), 0.0, 1.0);
    float3 _236 = mix(float3(0.039999999105930328369140625), _210, float3(_212));
    float3 _244 = _236 + ((float3(1.0) - _236) * powr(1.0 - fast::clamp(dot(_208, _231), 0.0, 1.0), 5.0));
    float _248 = ((_235 * _235) * (_233 - 1.0)) + 1.0;
    float _252 = ((_211 + 1.0) * (_211 + 1.0)) / 8.0;
    return ((((float3(1.0) - _244) * (1.0 - _212)) * _210) + (_244 * (_233 / fast::max((((4.0 * _248) * _248) * ((fast::max(dot(_207, _208), 0.001000000047497451305389404296875) * (1.0 - _252)) + _252)) * ((_227 * (1.0 - _252)) + _252), 9.9999997473787516355514526367188e-06)))) * (_227 / 3.1415927410125732421875);
}

fragment DeferredMultiLight_out DeferredMultiLight(constant _28& _27 [[buffer(0)]], constant _31& _30 [[buffer(1)]], constant _41& _40 [[buffer(13)]], texture2d<float> _33 [[texture(2)]], texture2d<float> _35 [[texture(3)]], texture2d<float> _36 [[texture(4)]], depth2d<float> _37 [[texture(5)]], depth2d<float> _39 [[texture(6)]], float4 gl_FragCoord [[position]])
{
    float _303 = 0.0;
    uint _298 = 0u;
    uint _302 = 0u;
    float3 _295 = float3(0.0);
    float _300 = 0.0;
    uint2 _361 = uint2(4294967295u);
    uint2 _415 = uint2(4294967295u);
    DeferredMultiLight_out out = {};
    int2 _308 = int2(fast::clamp(gl_FragCoord.xy, float2(-2147483648.0), float2(2147483520.0)));
    float4 _309 = float4(_37.read(uint2(_308), 0));
    float _310 = _309.x;
    if (_310 >= 1.0)
    {
        out.m_277 = float4(0.0, 0.0, 0.0, 1.0);
        return out;
    }
    float4 _327 = _27._m0._m1 * float4((((gl_FragCoord.xy / float2(uint2(_37.get_width(0u), _37.get_height(0u)))) * 2.0) - float2(1.0)) * float2(1.0, _30._m0._m3.w), _310, 1.0);
    float3 _331 = _327.xyz / float3(_327.w);
    float3 _336 = fast::normalize(_30._m0._m1.xyz - _331);
    float3 _341 = fast::normalize((_35.read(uint2(_308), 0).xyz * 2.0) - float3(1.0));
    float3 _343 = _33.read(uint2(_308), 0).xyz;
    float3 _345 = _36.read(uint2(_308), 0).xyz;
    float _347 = fast::max(_345.y, 0.04500000178813934326171875);
    _295 = ((_343 * _30._m0._m4.xyz) * _30._m0._m4.w) * _345.x;
    for (;;)
    {
        if (all(uint2(0u) == _361))
        {
            break;
        }
        _361 -= uint2(uint(_361.y == 0u), 1u);
        if (!(_298 < min(4u, _40._m0._m0.x)))
        {
            break;
        }
        _300 = 1.0;
        if (_298 == 0u)
        {
            _300 = _45(_331, _30, _39);
        }
        _295 += (((_213(_341, _336, -fast::normalize(_40._m0._m1[_298]._m2.xyz), _343, _347, _345.z) * _40._m0._m1[_298]._m3.xyz) * _40._m0._m1[_298]._m2.w) * _300);
        _298++;
        continue;
    }
    for (;;)
    {
        if (all(uint2(0u) == _415))
        {
            break;
        }
        _415 -= uint2(uint(_415.y == 0u), 1u);
        if (!(_302 < min(128u, _40._m0._m0.y)))
        {
            break;
        }
        float3 _442 = _40._m0._m2[_302]._m0.xyz - _331;
        float _443 = length(_442);
        float3 _446 = _442 / float3(fast::max(_443, 9.9999997473787516355514526367188e-05));
        _303 = fast::clamp(1.0 - (_443 / fast::max(_40._m0._m2[_302]._m3.x, 9.9999997473787516355514526367188e-05)), 0.0, 1.0);
        _303 *= _303;
        if (_40._m0._m2[_302]._m8 == 2)
        {
            _303 *= fast::clamp((dot(_40._m0._m2[_302]._m2.xyz, -_446) - _40._m0._m2[_302]._m5.x) / fast::max(_40._m0._m2[_302]._m7 - _40._m0._m2[_302]._m5.x, 9.9999997473787516355514526367188e-06), 0.0, 1.0);
        }
        if (_303 > 0.0)
        {
            _295 += (((_213(_341, _336, _446, _343, _347, _345.z) * _40._m0._m2[_302]._m4.xyz) * _40._m0._m2[_302]._m1.x) * _303);
        }
        _302++;
        continue;
    }
    out.m_277 = float4(_295, 1.0);
    return out;
}
