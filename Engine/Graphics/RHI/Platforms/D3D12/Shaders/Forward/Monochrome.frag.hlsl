Texture2D<float4> _9 : register(t0, space0);

static float4 gl_FragCoord;
static float4 _72;

struct SPIRV_Cross_Input
{
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 _72 : SV_Target0;
};

uint2 spvTextureSize(Texture2D<float4> Tex, uint Level, out uint Param)
{
    uint2 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, Param);
    return ret;
}

float3 _13(int2 _12)
{
    uint _37_dummy_parameter;
    float3 _45 = max(_9.Load(int3(min(max(_12, int2(0, 0)), (int2(spvTextureSize(_9, 0u, _37_dummy_parameter)) - int2(1, 1))), 0)).xyz, 0.0f.xxx) * 1.2000000476837158203125f;
    return pow(clamp((_45 * ((_45 * 2.5099999904632568359375f) + 0.02999999932944774627685546875f.xxx)) / ((_45 * ((_45 * 2.4300000667572021484375f) + 0.589999973773956298828125f.xxx)) + 0.14000000059604644775390625f.xxx), 0.0f.xxx, 1.0f.xxx), 0.4545454680919647216796875f.xxx);
}

float _60(float3 _59)
{
    return dot(_59, float3(0.2125999927520751953125f, 0.715200006961822509765625f, 0.072200000286102294921875f));
}

void frag_main()
{
    _72 = float4(_60(_13(int2(clamp(gl_FragCoord.xy, (-2147483648.0f).xx, 2147483520.0f.xx)))).xxx, 1.0f);
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output._72 = _72;
    return stage_output;
}
