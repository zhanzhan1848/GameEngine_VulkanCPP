// Diffuse environment radiance is integrated only after a certified escape
// through the complete world BVH. Directions use a cosine-weighted PDF.
#ifndef PRIMAL_WORLD_SKY_GLSL
#define PRIMAL_WORLD_SKY_GLSL
const float worldSkyPi = 3.14159265359;
uint worldSkySamples() { return worldLights.header.x >> 16u; }

vec3 worldSkyRay(vec3 normal, vec2 xi) {
    vec3 n = normalize(normal);
    vec3 tangent = normalize(cross(abs(n.y) < 0.9 ? vec3(0,1,0) : vec3(1,0,0), n));
    float phi = 2.0 * worldSkyPi * xi.y;
    return n * sqrt(1.0 - xi.x) +
           (tangent * cos(phi) + cross(n,tangent) * sin(phi)) * sqrt(xi.x);
}

vec3 worldSkyIncident(textureCube environment, sampler filtering, vec3 p, vec3 n, vec2 xi) {
    vec3 direction = worldSkyRay(n, xi);
    if (analyticDirectionalVisibility(p, n, direction, 0.0002, worldLights.header.z == 1u) != 1)
        return vec3(0);
    return textureLod(samplerCube(environment,filtering),direction,0.0).rgb;
}

vec3 worldSkyIrradiance(textureCube environment, sampler filtering, vec3 p, vec3 n) {
    uint count = worldSkySamples();
    if (count == 0u) return vec3(0);
    vec3 sum = vec3(0);
    for (uint i=0u; i<count; ++i) {
        vec2 xi = vec2((float(i) + 0.5)/float(count),
                       fract(float(bitfieldReverse(i))*2.3283064365386963e-10 + 0.137));
        sum += worldSkyIncident(environment,filtering,p,n,xi);
    }
    return sum * (worldSkyPi / float(count));
}
#endif
