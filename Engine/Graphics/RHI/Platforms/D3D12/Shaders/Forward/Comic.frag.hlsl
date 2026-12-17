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
    int2 _130 = int2(clamp(gl_FragCoord.xy, (-2147483648.0f).xx, 2147483520.0f.xx));
    float _132 = _61(_14(_130));
    float _144 = 0.730000019073486328125f * (1.0f - _132);
    _109 = float4((0.02500000037252902984619140625f + ((0.949999988079071044921875f * smoothstep(_144 - 0.070000000298023223876953125f, _144 + 0.070000000298023223876953125f, length(frac(float2(gl_FragCoord.x + gl_FragCoord.y, gl_FragCoord.x - gl_FragCoord.y) / 8.0f.xx) - 0.5f.xx))) * (1.0f - smoothstep(0.04500000178813934326171875f, 0.14000000059604644775390625f, _72(_130, _132))))).xxx, 1.0f);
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
