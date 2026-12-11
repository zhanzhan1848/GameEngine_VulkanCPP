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

cbuffer _28_27 : register(b0, space0)
{
    _6 _27_m0 : packoffset(c0);
};

cbuffer _31_30 : register(b1, space0)
{
    _12 _30_m0 : packoffset(c0);
};

cbuffer _41_40 : register(b13, space0)
{
    _20 _40_m0 : packoffset(c0);
};

Texture2D<float4> _33 : register(t2, space0);
Texture2D<float4> _35 : register(t3, space0);
Texture2D<float4> _36 : register(t4, space0);
Texture2D<float4> _37 : register(t5, space0);
Texture2D<float4> _39 : register(t6, space0);

static float4 gl_FragCoord;
static float4 _277;

struct SPIRV_Cross_Input
{
    // Blit.vert places TEXCOORD0 in register 0 and SV_Position in register 1.
    float2 unusedUV : TEXCOORD0;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 _277 : SV_Target0;
};

uint2 spvTextureSize(Texture2D<float4> Tex, uint Level, out uint Param)
{
    uint2 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, Param);
    return ret;
}

float _45(float3 _44)
{
    int _74 = -1;
    bool _68 = false;
    float _72 = 0.0f;
    bool _65 = false;
    bool _70 = false;
    uint2 _147 = uint2(4294967295u, 4294967295u);
    uint2 _168 = uint2(4294967295u, 4294967295u);
    float4 _85 = mul(float4(_44, 1.0f), _30_m0._m2[0u]);
    float3 _89 = _85.xyz / _85.w.xxx;
    float2 _100 = (float2(_89.x, _89.y * _30_m0._m3.w) * 0.5f) + 0.5f.xx;
    if (!any(bool2(_100.x < 0.0f.xx.x, _100.y < 0.0f.xx.y)))
    {
        _65 = any(bool2(_100.x >= 1.0f.xx.x, _100.y >= 1.0f.xx.y));
    }
    else
    {
        _65 = true;
    }
    if (!_65)
    {
        _68 = _89.z < 0.0f;
    }
    else
    {
        _68 = true;
    }
    if (!_68)
    {
        _70 = _89.z > 1.0f;
    }
    else
    {
        _70 = true;
    }
    if (_70)
    {
        return 1.0f;
    }
    uint _128_dummy_parameter;
    int2 _129 = int2(spvTextureSize(_39, 0u, _128_dummy_parameter));
    int2 _137 = int2(clamp(_100 * float2(_129), (-2147483648.0f).xx, 2147483520.0f.xx));
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _147.x, uint2(0u, 0u).y == _147.y)))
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
            if (all(bool2(uint2(0u, 0u).x == _168.x, uint2(0u, 0u).y == _168.y)))
            {
                break;
            }
            _168 -= uint2(uint(_168.y == 0u), 1u);
            if (!(_76 <= 1))
            {
                break;
            }
            _72 += float((_89.z - 0.006000000052154064178466796875f) <= _39.Load(int3(min(max((_137 + int2(_76, _74)), int2(0, 0)), (_129 - int2(1, 1))), 0)).x);
            _76++;
            continue;
        }
        _74++;
        continue;
    }
    return _72 / 9.0f;
}

float3 _213(float3 _207, float3 _208, float3 _209, float3 _210, float _211, float _212)
{
    float _227 = clamp(dot(_207, _209), 0.0f, 1.0f);
    float3 _231 = normalize(_209 + _208);
    float _233 = max(pow(_211, 4.0f), 9.9999997473787516355514526367188e-05f);
    float _235 = clamp(dot(_207, _231), 0.0f, 1.0f);
    float3 _236 = lerp(0.039999999105930328369140625f.xxx, _210, _212.xxx);
    float3 _244 = _236 + ((1.0f.xxx - _236) * pow(1.0f - clamp(dot(_208, _231), 0.0f, 1.0f), 5.0f));
    float _248 = ((_235 * _235) * (_233 - 1.0f)) + 1.0f;
    float _252 = ((_211 + 1.0f) * (_211 + 1.0f)) / 8.0f;
    return ((((1.0f.xxx - _244) * (1.0f - _212)) * _210) + (_244 * (_233 / max((((4.0f * _248) * _248) * ((max(dot(_207, _208), 0.001000000047497451305389404296875f) * (1.0f - _252)) + _252)) * ((_227 * (1.0f - _252)) + _252), 9.9999997473787516355514526367188e-06f)))) * (_227 / 3.1415927410125732421875f);
}

void frag_main()
{
    float _303 = 0.0f;
    uint _298 = 0u;
    uint _302 = 0u;
    float3 _295 = 0.0f.xxx;
    float _300 = 0.0f;
    uint2 _361 = uint2(4294967295u, 4294967295u);
    uint2 _415 = uint2(4294967295u, 4294967295u);
    int2 _308 = int2(clamp(gl_FragCoord.xy, (-2147483648.0f).xx, 2147483520.0f.xx));
    float4 _309 = _37.Load(int3(_308, 0));
    float _310 = _309.x;
    if (_310 >= 1.0f)
    {
        _277 = float4(0.0f, 0.0f, 0.0f, 1.0f);
        return;
    }
    uint _315_dummy_parameter;
    float4 _327 = mul(float4((((gl_FragCoord.xy / float2(spvTextureSize(_37, 0u, _315_dummy_parameter))) * 2.0f) - 1.0f.xx) * float2(1.0f, _30_m0._m3.w), _310, 1.0f), _27_m0._m1);
    float3 _331 = _327.xyz / _327.w.xxx;
    float3 _336 = normalize(_30_m0._m1.xyz - _331);
    float3 _341 = normalize((_35.Load(int3(_308, 0)).xyz * 2.0f) - 1.0f.xxx);
    float3 _343 = _33.Load(int3(_308, 0)).xyz;
    float3 _345 = _36.Load(int3(_308, 0)).xyz;
    float _347 = max(_345.y, 0.04500000178813934326171875f);
    _295 = ((_343 * _30_m0._m4.xyz) * _30_m0._m4.w) * _345.x;
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _361.x, uint2(0u, 0u).y == _361.y)))
        {
            break;
        }
        _361 -= uint2(uint(_361.y == 0u), 1u);
        if (!(_298 < min(4u, _40_m0._m0.x)))
        {
            break;
        }
        _300 = 1.0f;
        if (_298 == 0u)
        {
            _300 = _45(_331);
        }
        _295 += (((_213(_341, _336, -normalize(_40_m0._m1[_298]._m2.xyz), _343, _347, _345.z) * _40_m0._m1[_298]._m3.xyz) * _40_m0._m1[_298]._m2.w) * _300);
        _298++;
        continue;
    }
    for (;;)
    {
        if (all(bool2(uint2(0u, 0u).x == _415.x, uint2(0u, 0u).y == _415.y)))
        {
            break;
        }
        _415 -= uint2(uint(_415.y == 0u), 1u);
        if (!(_302 < min(128u, _40_m0._m0.y)))
        {
            break;
        }
        float3 _442 = _40_m0._m2[_302]._m0.xyz - _331;
        float _443 = length(_442);
        float3 _446 = _442 / max(_443, 9.9999997473787516355514526367188e-05f).xxx;
        _303 = clamp(1.0f - (_443 / max(_40_m0._m2[_302]._m3.x, 9.9999997473787516355514526367188e-05f)), 0.0f, 1.0f);
        _303 *= _303;
        if (_40_m0._m2[_302]._m8 == 2)
        {
            _303 *= clamp((dot(_40_m0._m2[_302]._m2.xyz, -_446) - _40_m0._m2[_302]._m5.x) / max(_40_m0._m2[_302]._m7 - _40_m0._m2[_302]._m5.x, 9.9999997473787516355514526367188e-06f), 0.0f, 1.0f);
        }
        if (_303 > 0.0f)
        {
            _295 += (((_213(_341, _336, _446, _343, _347, _345.z) * _40_m0._m2[_302]._m4.xyz) * _40_m0._m2[_302]._m1.x) * _303);
        }
        _302++;
        continue;
    }
    _277 = float4(_295, 1.0f);
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output._277 = _277;
    return stage_output;
}
