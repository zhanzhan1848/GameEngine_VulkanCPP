// Fullscreen triangle vertex shader for EditorTextureCopy on D3D12 (HLSL 2021).
// Mirrors Engine/Graphics/Vulkan/Shaders/Nanite/EditorTextureCopy.wgsl (editor_texture_copy_vs).

struct StageInput {
    uint vertexIndex : SV_VertexID;
};

struct StageOutput {
    float2 uv       : TEXCOORD0;
    float4 position : SV_Position;
};

StageOutput main(StageInput input) {
    float2 p = float2(float((input.vertexIndex << 1u) & 2u), float(input.vertexIndex & 2u));
    StageOutput output;
    output.position = float4(2.0f * p - 1.0f, 0.0f, 1.0f);
    // The negative-height D3D12 viewport places p.y = 0 at the top of the layer.
    output.uv = p;
    return output;
}
