Texture2D<float4> _10 : register(t0, space0);

static float4 gl_FragCoord;
static float4 _109;

struct SPIRV_Cross_Input
{
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 _109 : SV_Target0;
};

uint2 spvTextureSize(Texture2D<float4> Tex, uint Level, out uint Param)
{
    uint2 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, Param);
    return ret;
}

float3 _14(int2 _13)
{
    uint _38_dummy_parameter;
    float3 _46 = max(_10.Load(int3(min(max(_13, int2(0, 0)), (int2(spvTextureSize(_10, 0u, _38_dummy_parameter)) - int2(1, 1))), 0)).xyz, 0.0f.xxx) * 1.2000000476837158203125f;
    return pow(clamp((_46 * ((_46 * 2.5099999904632568359375f) + 0.02999999932944774627685546875f.xxx)) / ((_46 * ((_46 * 2.4300000667572021484375f) + 0.589999973773956298828125f.xxx)) + 0.14000000059604644775390625f.xxx), 0.0f.xxx, 1.0f.xxx), 0.4545454680919647216796875f.xxx);
}

float _61(float3 _60)
{
    return dot(_60, float3(0.2125999927520751953125f, 0.715200006961822509765625f, 0.072200000286102294921875f));
}

float _72(int2 _70, float _71)
{
    float2 _87 = abs(float2(_61(_14(_70 + int2(1, 0))), _61(_14(_70 + int2(0, 1)))) - _71.xx);
    float2 _97 = abs(float2(_61(_14(_70 - int2(1, 0))), _61(_14(_70 - int2(0, 1)))) - _71.xx);
    return max(max(_87.x, _87.y), max(_97.x, _97.y));
}

void frag_main()
{
    int2 _135 = int2(clamp(gl_FragCoord.xy, (-2147483648.0f).xx, 2147483520.0f.xx));
    float3 _136 = _14(_135);
    float _137 = _61(_136);
    _109 = float4(clamp(((((floor(_137 * 4.999000072479248046875f) * 0.20999999344348907470703125f) + 0.07500000298023223876953125f).xxx + ((_136 - _137.xxx) * 1.25f)) * lerp(float3(0.829999983310699462890625f, 0.87999999523162841796875f, 1.0f), float3(1.0499999523162841796875f, 1.0099999904632568359375f, 0.959999978542327880859375f), _137.xxx)) * (1.0f - (0.699999988079071044921875f * smoothstep(0.0900000035762786865234375f, 0.23000000417232513427734375f, _72(_135, _137)))), 0.0f.xxx, 1.0f.xxx), 1.0f);
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output._109 = _109;
    return stage_output;
}
