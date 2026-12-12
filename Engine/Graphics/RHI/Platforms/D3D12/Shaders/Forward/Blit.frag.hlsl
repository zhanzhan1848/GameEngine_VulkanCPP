// Vulkan reference: Forward/Blit.frag (main).
Texture2D<float4> inputTex : register(t0, space0);
SamplerState inputSamp : register(s1, space0);

struct StageInput
{
    float2 inUv : TEXCOORD0;
};

struct StageOutput
{
    float4 outColor : SV_Target0;
};

StageOutput main(StageInput input)
{
    StageOutput output = (StageOutput)0;
    float3 color = inputTex.Sample(inputSamp, input.inUv).xyz;
#ifdef PRIMAL_FORWARD_HDR
    float3 x = max(color, 0.0f) * 1.2f;
    color = pow(saturate(x * (2.51f * x + 0.03f) / (x * (2.43f * x + 0.59f) + 0.14f)), 1.0f / 2.2f);
#endif
    output.outColor = float4(color, 1.0f);
    return output;
}
