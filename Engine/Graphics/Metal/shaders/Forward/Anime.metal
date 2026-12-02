#pragma clang diagnostic ignored "-Wmissing-prototypes"

#include <metal_stdlib>
#include <simd/simd.h>

using namespace metal;

struct Anime_out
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

fragment Anime_out Anime(texture2d<float> _10 [[texture(0)]], float4 gl_FragCoord [[position]])
{
    Anime_out out = {};
    int2 _135 = int2(fast::clamp(gl_FragCoord.xy, float2(-2147483648.0), float2(2147483520.0)));
    float3 _136 = _14(_135, _10);
    float _137 = _61(_136);
    out.m_109 = float4(fast::clamp(((float3((floor(_137 * 4.999000072479248046875) * 0.20999999344348907470703125) + 0.07500000298023223876953125) + ((_136 - float3(_137)) * 1.25)) * mix(float3(0.829999983310699462890625, 0.87999999523162841796875, 1.0), float3(1.0499999523162841796875, 1.0099999904632568359375, 0.959999978542327880859375), float3(_137))) * (1.0 - (0.699999988079071044921875 * smoothstep(0.0900000035762786865234375, 0.23000000417232513427734375, _72(_135, _137, _10)))), float3(0.0), float3(1.0)), 1.0);
    return out;
}
