struct _6
{
    row_major float4x4 _m0;
    row_major float4x4 _m1;
    row_major float4x4 _m2;
};

struct _12
{
    float4 _m0[15];
    float4 _m1;
    row_major float4x4 _m2[4];
    float4 _m3;
    float4 _m4;
};

struct _13
{
    row_major float4x4 _m0[4];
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
    row_major float4x4 _m11;
};

struct _20
{
    uint4 _m0;
    _13 _m1[4];
    _15 _m2[128];
};

cbuffer _30_29 : register(b0, space0)
{
    _6 _29_m0 : packoffset(c0);
};

cbuffer _33_32 : register(b1, space0)
{
    _12 _32_m0 : packoffset(c0);
};

cbuffer _50_49 : register(b13, space0)
{
    _20 _49_m0 : packoffset(c0);
};

Texture2D<float4> _35 : register(t2, space0);
Texture2D<float4> _37 : register(t3, space0);
Texture2D<float4> _38 : register(t4, space0);
Texture2D<float4> _39 : register(t5, space0);
Texture2D<float4> _41 : register(t6, space0);
TextureCube<float4> _42 : register(t8, space0);
TextureCube<float4> _44 : register(t9, space0);
Texture2D<float4> _45 : register(t10, space0);
SamplerState _46 : register(s11, space0);
SamplerState _48 : register(s12, space0);

static float4 gl_FragCoord;
static float4 _286;

struct SPIRV_Cross_Input
{
    float2 unusedUV : TEXCOORD0;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 _286 : SV_Target0;
};

uint2 spvTextureSize(Texture2D<float4> Tex, uint Level, out uint Param)
{
    uint2 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, Param);
    return ret;
}

uint2 spvTextureSize(TextureCube<float4> Tex, uint Level, out uint Param)
{
    uint2 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, Param);
    return ret;
}

float _54(float3 _53)
{
    int _83 = -1;
    bool _77 = false;
    float _81 = 0.0f;
    bool _74 = false;
    bool _79 = false;
    uint2 _156 = uint2(4294967295u, 4294967295u);
    uint2 _177 = uint2(4294967295u, 4294967295u);
    float4 _94 = mul(float4(_53, 1.0f), _32_m0._m2[0u]);
    float3 _98 = _94.xyz / _94.w.xxx;
    float2 _109 = (float2(_98.x, _98.y * _32_m0._m3.w) * 0.5f) + 0.5f.xx;
    if (!any(bool2(_109.x < 0.0f.xx.x, _109.y < 0.0f.xx.y)))
    {
        _74 = any(bool2(_109.x >= 1.0f.xx.x, _109.y >= 1.0f.xx.y));
    }
    else
    {
        _74 = true;
    }
    if (!_74)
    {
        _77 = _98.z < 0.0f;
    }
    else
    {
        _77 = true;
    }
    if (!_77)
    {
        _79 = _98.z > 1.0f;
    }
    else
    {
        _79 = true;
    }
    if (_79)
    {
        return 1.0f;
    }
    uint _137_dummy_parameter;
    int2 _138 = int2(spvTextureSize(_41, 0u, _137_dummy_parameter));
    int2 _146 = int2(clamp(_109 * float2(_138), (-2147483648.0f).xx, 2147483520.0f.xx));
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _156.x, uint2(0u, 0u).y == _156.y)))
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
            if (all(bool2(uint2(0u, 0u).x == _177.x, uint2(0u, 0u).y == _177.y)))
            {
                break;
            }
            _177 -= uint2(uint(_177.y == 0u), 1u);
            if (!(_85 <= 1))
            {
                break;
            }
            _81 += float((_98.z - 0.006000000052154064178466796875f) <= _41.Load(int3(min(max((_146 + int2(_85, _83)), int2(0, 0)), (_138 - int2(1, 1))), 0)).x);
            _85++;
            continue;
        }
        _83++;
        continue;
    }
    return _81 / 9.0f;
}

float3 _222(float3 _216, float3 _217, float3 _218, float3 _219, float _220, float _221)
{
    float _236 = clamp(dot(_216, _218), 0.0f, 1.0f);
    float3 _240 = normalize(_218 + _217);
    float _242 = max(pow(_220, 4.0f), 9.9999997473787516355514526367188e-05f);
    float _244 = clamp(dot(_216, _240), 0.0f, 1.0f);
    float3 _245 = lerp(0.039999999105930328369140625f.xxx, _219, _221.xxx);
    float3 _253 = _245 + ((1.0f.xxx - _245) * pow(1.0f - clamp(dot(_217, _240), 0.0f, 1.0f), 5.0f));
    float _257 = ((_244 * _244) * (_242 - 1.0f)) + 1.0f;
    float _261 = ((_220 + 1.0f) * (_220 + 1.0f)) / 8.0f;
    return ((((1.0f.xxx - _253) * (1.0f - _221)) * _219) + (_253 * (_242 / max((((4.0f * _257) * _257) * ((max(dot(_216, _217), 0.001000000047497451305389404296875f) * (1.0f - _261)) + _261)) * ((_236 * (1.0f - _261)) + _261), 9.9999997473787516355514526367188e-06f)))) * (_236 / 3.1415927410125732421875f);
}

void frag_main()
{
    float _322 = 0.0f;
    uint _317 = 0u;
    bool _326 = false;
    uint _321 = 0u;
    float3 _314 = 0.0f.xxx;
    bool _324 = false;
    float _319 = 0.0f;
    uint2 _439 = uint2(4294967295u, 4294967295u);
    uint2 _491 = uint2(4294967295u, 4294967295u);
    int2 _331 = int2(clamp(gl_FragCoord.xy, (-2147483648.0f).xx, 2147483520.0f.xx));
    float4 _332 = _39.Load(int3(_331, 0));
    float _333 = _332.x;
    if (_333 >= 1.0f)
    {
        _286 = float4(0.0f, 0.0f, 0.0f, 1.0f);
        return;
    }
    uint _338_dummy_parameter;
    float4 _350 = mul(float4((((gl_FragCoord.xy / float2(spvTextureSize(_39, 0u, _338_dummy_parameter))) * 2.0f) - 1.0f.xx) * float2(1.0f, _32_m0._m3.w), _333, 1.0f), _29_m0._m1);
    float3 _354 = _350.xyz / _350.w.xxx;
    float3 _359 = normalize(_32_m0._m1.xyz - _354);
    float4 _360 = _37.Load(int3(_331, 0));
    float3 _364 = normalize((_360.xyz * 2.0f) - 1.0f.xxx);
    float3 _366 = _35.Load(int3(_331, 0)).xyz;
    float3 _368 = _38.Load(int3(_331, 0)).xyz;
    float _370 = max(_368.y, 0.04500000178813934326171875f);
    _314 = ((_366 * _32_m0._m4.xyz) * _32_m0._m4.w) * _368.x;
    if (_49_m0._m0.z != 0u)
    {
        float _388 = clamp(dot(_364, _359), 0.0f, 1.0f);
        float3 _390 = lerp(0.039999999105930328369140625f.xxx, _366, _368.z.xxx);
        float3 _399 = _390 + ((max((1.0f - _370).xxx, _390) - _390) * pow(1.0f - _388, 5.0f));
        uint _408;
        spvTextureSize(_44, 0u, _408);
        float2 _421 = _45.SampleLevel(_48, float2(_388, _370), 0.0f).xy;
        _314 += ((((((1.0f.xxx - _399) * (1.0f - _368.z)) * _366) * _42.SampleLevel(_46, _364, 0.0f).xyz) + (_44.SampleLevel(_46, reflect(-_359, _364), _370 * float(_408 - 1u)).xyz * ((_399 * _421.x) + _421.y.xxx))) * _368.x);
    }
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _439.x, uint2(0u, 0u).y == _439.y)))
        {
            break;
        }
        _439 -= uint2(uint(_439.y == 0u), 1u);
        if (!(_317 < min(4u, _49_m0._m0.x)))
        {
            break;
        }
        _319 = 1.0f;
        if (_317 == 0u)
        {
            _319 = _54(_354);
        }
        _314 += (((_222(_364, _359, -normalize(_49_m0._m1[_317]._m2.xyz), _366, _370, _368.z) * _49_m0._m1[_317]._m3.xyz) * _49_m0._m1[_317]._m2.w) * _319);
        _317++;
        continue;
    }
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _491.x, uint2(0u, 0u).y == _491.y)))
        {
            break;
        }
        _491 -= uint2(uint(_491.y == 0u), 1u);
        if (!(_321 < min(128u, _49_m0._m0.y)))
        {
            break;
        }
        uint _512 = _321;
        float3 _518 = _49_m0._m2[_512]._m0.xyz - _354;
        float _519 = length(_518);
        float3 _522 = _518 / max(_519, 9.9999997473787516355514526367188e-05f).xxx;
        float _526 = dot(_49_m0._m2[_512]._m2.xyz, -_522);
        _322 = 0.0f;
        if (_49_m0._m2[_512]._m10 > 0.5f)
        {
            if (!(_519 <= 9.9999999747524270787835121154785e-07f))
            {
                if (_49_m0._m2[_512]._m3.x > 0.0f)
                {
                    _326 = _519 >= _49_m0._m2[_512]._m3.x;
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
            _322 = 1.0f / max(_519 * _519, 9.9999997473787516355514526367188e-05f);
            if (_49_m0._m2[_512]._m3.x > 0.0f)
            {
                _322 *= (1.0f - smoothstep(0.800000011920928955078125f, 1.0f, _519 / _49_m0._m2[_512]._m3.x));
            }
            if (_49_m0._m2[_512]._m8 == 2)
            {
                if (_49_m0._m2[_512]._m7 == _49_m0._m2[_512]._m5.x)
                {
                    _322 *= step(_49_m0._m2[_512]._m7, _526);
                }
                else
                {
                    _322 *= smoothstep(_49_m0._m2[_512]._m5.x, _49_m0._m2[_512]._m7, _526);
                }
            }
        }
        else
        {
            _322 = clamp(1.0f - (_519 / max(_49_m0._m2[_512]._m3.x, 9.9999997473787516355514526367188e-05f)), 0.0f, 1.0f);
            _322 *= _322;
            if (_49_m0._m2[_512]._m8 == 2)
            {
                _322 *= clamp((_526 - _49_m0._m2[_512]._m5.x) / max(_49_m0._m2[_512]._m7 - _49_m0._m2[_512]._m5.x, 9.9999997473787516355514526367188e-06f), 0.0f, 1.0f);
            }
        }
        if (_322 > 0.0f)
        {
            _314 += (((_222(_364, _359, _522, _366, _370, _368.z) * _49_m0._m2[_512]._m4.xyz) * _49_m0._m2[_512]._m1.x) * _322);
        }
        uint _627 = _321;
        _321 = _627 + 1u;
        continue;
    }
    _286 = float4(_314 + (_366 * (3.0f * clamp(1.0f - _360.w, 0.0f, 1.0f))), 1.0f);
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output._286 = _286;
    return stage_output;
}
