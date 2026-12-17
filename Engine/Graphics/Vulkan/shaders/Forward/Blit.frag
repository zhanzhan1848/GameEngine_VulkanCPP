#version 450 core

// T4.6.5 part 3 — Vulkan port of Forward/DeferredLighting.metal fragmentBlit
//
// Blit copies the output of ToneMappingPass. SceneBlit receives linear
// forward lighting and uses the same display transform as Metal fragmentBlit.
// Entry point: main
//
// Descriptor layout (matches blit_set_layout_, cpp:562-565):
//   set 0 binding 0 = SampledImage (LDR ToneMapping_Output)
//   set 0 binding 1 = Sampler (default_sampler_)
//
// Engine convention: separate SampledImage + Sampler descriptors combined
// via sampler2D(tex, samp) idiom (matches Skybox.frag).

#extension GL_EXT_samplerless_texture_functions : enable

layout(set = 0, binding = 0) uniform texture2D inputTex;
layout(set = 0, binding = 1) uniform sampler inputSamp;

layout(location = 0) in vec2 inUv;
layout(location = 0) out vec4 outColor;

void main() {
    vec3 color = texture(sampler2D(inputTex, inputSamp), inUv).rgb;
#ifdef PRIMAL_FORWARD_HDR
    vec3 x = max(color, vec3(0.0)) * 1.2;
    color = pow(clamp(x * (2.51 * x + 0.03) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0), vec3(1.0 / 2.2));
#endif
    outColor = vec4(color, 1.0);
}
