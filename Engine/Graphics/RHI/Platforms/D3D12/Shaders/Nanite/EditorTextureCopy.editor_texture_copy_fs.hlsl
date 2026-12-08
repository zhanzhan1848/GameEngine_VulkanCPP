// Fragment shader for EditorTextureCopy on D3D12 (HLSL 2021).
// Mirrors Engine/Graphics/Vulkan/Shaders/Nanite/EditorTextureCopy.wgsl (editor_texture_copy_fs).

Texture2D<float4> source    : register(t0, space0);
SamplerState      filtering : register(s1, space0);
cbuffer ScaleCB : register(b2, space0) {
    float4 scale : packoffset(c0);
};

struct StageInput {
    float2 uv : TEXCOORD0;
};

float4 main(StageInput input) : SV_Target0 {
    return source.Sample(filtering, input.uv * scale.xy);
}
