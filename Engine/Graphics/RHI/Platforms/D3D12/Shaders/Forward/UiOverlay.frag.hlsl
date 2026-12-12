Texture2D<float4> uiTexture : register(t0, space0);
SamplerState uiSampler : register(s1, space0);

float4 main(float2 uv : TEXCOORD0) : SV_Target0 {
    return uiTexture.Sample(uiSampler, uv);
}
