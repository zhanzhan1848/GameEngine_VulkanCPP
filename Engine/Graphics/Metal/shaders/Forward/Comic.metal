#pragma clang diagnostic ignored "-Wmissing-prototypes"

#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;

struct Comic_out
{
    float4 m_109 [[color(0)]];
};

static inline __attribute__((always_inline))
float3 _14(int2 _13, texture2d<float> _10)
{
    float3 _46 = fast::max(_10.read(uint2(min(max(_13, int2(0)), (int2(uint2(_10.get_width(0u), _10.get_height(0u))) - int2(1)))), 0).xyz, float3(0.0)) * 1.2000000476837158203125;
    return powr(fast::clamp((_46 * ((_46 * 2.5099999904632568359375) + float3(0.02999999932944774627685546875))) / ((_46 * ((_46 * 2.4300000667572021484375) + float3(0.589999973773956298828125))) + float3(0.14000000059604644775390625)), float3(0.0), float3(1.0)), float3(0.4545454680919647216796875));
}

static inline __attribute__((always_inline))
float _61(float3 _60)
{
    return dot(_60, float3(0.2125999927520751953125, 0.715200006961822509765625, 0.072200000286102294921875));
}

static inline __attribute__((always_inline))
float _72(int2 _70, float _71, texture2d<float> _10)
{
    float2 _87 = abs(float2(_61(_14(_70 + int2(1, 0), _10)), _61(_14(_70 + int2(0, 1), _10))) - float2(_71));
    float2 _97 = abs(float2(_61(_14(_70 - int2(1, 0), _10)), _61(_14(_70 - int2(0, 1), _10))) - float2(_71));
    return fast::max(fast::max(_87.x, _87.y), fast::max(_97.x, _97.y));
}

fragment Comic_out Comic(texture2d<float> _10 [[texture(0)]], float4 gl_FragCoord [[position]])
{
    Comic_out out = {};
    int2 _130 = int2(fast::clamp(gl_FragCoord.xy, float2(-2147483648.0), float2(2147483520.0)));
    float _132 = _61(_14(_130, _10));
    float _144 = 0.730000019073486328125 * (1.0 - _132);
    out.m_109 = float4(float3(0.02500000037252902984619140625 + ((0.949999988079071044921875 * smoothstep(_144 - 0.070000000298023223876953125, _144 + 0.070000000298023223876953125, length(fract(float2(gl_FragCoord.x + gl_FragCoord.y, gl_FragCoord.x - gl_FragCoord.y) / float2(8.0)) - float2(0.5)))) * (1.0 - smoothstep(0.04500000178813934326171875, 0.14000000059604644775390625, _72(_130, _132, _10))))), 1.0);
    return out;
}
