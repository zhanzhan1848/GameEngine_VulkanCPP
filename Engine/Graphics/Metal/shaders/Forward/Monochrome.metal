#pragma clang diagnostic ignored "-Wmissing-prototypes"

#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;

struct Monochrome_out
{
    float4 m_72 [[color(0)]];
};

static inline __attribute__((always_inline))
float3 _13(int2 _12, texture2d<float> _9)
{
    float3 _45 = fast::max(_9.read(uint2(min(max(_12, int2(0)), (int2(uint2(_9.get_width(0u), _9.get_height(0u))) - int2(1)))), 0).xyz, float3(0.0)) * 1.2000000476837158203125;
    return powr(fast::clamp((_45 * ((_45 * 2.5099999904632568359375) + float3(0.02999999932944774627685546875))) / ((_45 * ((_45 * 2.4300000667572021484375) + float3(0.589999973773956298828125))) + float3(0.14000000059604644775390625)), float3(0.0), float3(1.0)), float3(0.4545454680919647216796875));
}

static inline __attribute__((always_inline))
float _60(float3 _59)
{
    return dot(_59, float3(0.2125999927520751953125, 0.715200006961822509765625, 0.072200000286102294921875));
}

fragment Monochrome_out Monochrome(texture2d<float> _9 [[texture(0)]], float4 gl_FragCoord [[position]])
{
    Monochrome_out out = {};
    out.m_72 = float4(float3(_60(_13(int2(fast::clamp(gl_FragCoord.xy, float2(-2147483648.0), float2(2147483520.0))), _9))), 1.0);
    return out;
}
