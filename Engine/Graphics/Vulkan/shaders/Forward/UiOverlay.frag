#version 450 core

layout(set = 0, binding = 0) uniform texture2D uiTexture;
layout(set = 0, binding = 1) uniform sampler uiSampler;
layout(location = 0) in vec2 inUv;
layout(location = 0) out vec4 outColor;

void main() {
    outColor = texture(sampler2D(uiTexture, uiSampler), inUv);
}
