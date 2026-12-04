// One u32 per original framebuffer pixel, with 2-bit answers encoded as
// unknown=0, blocked=1, visible=2. Header and capture frame come from the host.
layout(set=0, binding=38, std430) buffer ScreenSunAudit { uint words[]; } screenAudit;
const uint auditSeen = 1u << 30;
const uint auditQueried = 1u << 31;

int screenAuditPixel() {
    if (gl_HelperInvocation || screenAudit.words.length() <= 8) return -1;
    ivec2 size = ivec2(screenAudit.words[2], screenAudit.words[3]);
    ivec2 p = ivec2(gl_FragCoord.xy);
    if (screenAudit.words.length() - 8 != size.x * size.y || any(greaterThanEqual(p, size))) return -1;
    return 8 + p.y * size.x + p.x;
}

void markScreenSunAudit(uint stage) {
    int pixel = screenAuditPixel();
    if (pixel >= 0) screenAudit.words[pixel] = auditSeen | (stage << 20);
}

// Classify the depth bounds alone to distinguish an interval decision from a
// decision reached by examining the projected cell's triangle list.
int auditSunInterval(vec3 receiver) {
    if (worldSun.bounds.length() < 5) return -1;
    vec3 p = receiver - worldSun.bounds[4].xyz;
    vec4 grid = worldSun.bounds[3];
    vec2 q = (vec2(dot(p, worldSun.bounds[0].xyz), dot(p, worldSun.bounds[1].xyz)) -
              vec2(worldSun.bounds[0].w, worldSun.bounds[1].w)) / grid.xy;
    if (any(isnan(q)) || any(isinf(q)) || any(lessThan(q, vec2(0))) ||
        any(greaterThanEqual(q, vec2(grid.z)))) return -1;
    ivec2 cell = ivec2(floor(q));
    int first = 5 + 2 * (int(grid.z) * cell.y + cell.x);
    if (first + 1 >= worldSun.bounds.length()) return -1;
    vec2 f = fract(q);
    vec4 w = vec4((1. - f.x) * (1. - f.y), f.x * (1. - f.y), (1. - f.x) * f.y, f.x * f.y);
    float z = dot(p, worldSun.bounds[2].xyz);
    if (z > dot(worldSun.bounds[first], w) + grid.w) return 1;
    if (z < dot(worldSun.bounds[first + 1], w) - grid.w) return 0;
    return -1;
}

int auditSunCascade(uint cascade, vec3 receiver) {
    vec4 clip = worldSun.vp[cascade] * vec4(receiver, 1.);
    if (!(clip.w > 0.)) return -1;
    vec3 ndc = clip.xyz / clip.w;
    if (cascade == 0u) return worldSunBlocker(worldSunDepth0, ndc);
    if (cascade == 1u) return worldSunBlocker(worldSunDepth1, ndc);
    if (cascade == 2u) return worldSunBlocker(worldSunDepth2, ndc);
    return worldSunBlocker(worldSunDepth3, ndc);
}

void auditWorldSunScreen(uint index, WorldLightRecord light, vec3 world, vec3 normal, vec3 L,
                         int saved, int finalVisibility) {
    int pixel = screenAuditPixel();
    if (pixel < 0 || !worldSunOwner(index, light)) return;
    vec3 receiver = world + normalize(normal) * light.coneBias.y;
    int interval = auditSunInterval(receiver);
    int projected = worldSunBoundVisibility(receiver, L);
    int exact = analyticDirectionalVisibility(world, normal, L, light.coneBias.y, true);
    uint results = uint(saved + 1) | (uint(projected + 1) << 2) |
                   (uint(exact + 1) << 12) | (uint(finalVisibility + 1) << 14) | (uint(interval + 1) << 16);
    for (uint c = 0u; c < 4u; ++c) results |= uint(auditSunCascade(c, receiver) + 1) << (4u + 2u * c);
    screenAudit.words[pixel] = auditSeen | auditQueried | results;
}
