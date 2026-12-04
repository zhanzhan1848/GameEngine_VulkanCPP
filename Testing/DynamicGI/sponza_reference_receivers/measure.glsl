// This entry runs the production pass for every tile before any diagnostic work.
// Only the work-marker prefix is reserved for the independent measurement.
shared vec4 roiSums[64];
shared uint roiUnknowns[64];

uint roiHash(uint x) {
    x ^= x >> 16u; x *= 0x7feb352du;
    x ^= x >> 15u; x *= 0x846ca68bu;
    return x ^ (x >> 16u);
}

float roiUnit(uint x) { return float(x >> 8u) * (1.0 / 16777216.0); }

float roiRadicalInverse(uint i, uint base) {
    float scale = 1.0 / float(base);
    float result = 0.0;
    while (i != 0u) {
        result += float(i % base) * scale;
        i /= base;
        scale /= float(base);
    }
    return result;
}

void main() {
    productBounce();
    const uint pointCount = 20u, recordWords = 25u, parts = 4u, perPart = 2048u;
    uint group = gl_WorkGroupID.x + gl_WorkGroupID.y * gl_NumWorkGroups.x;
    if (group >= pointCount * parts || work.state.length() < pointCount * recordWords) return;

    uint point = group / parts, part = group % parts;
    uint row = point * recordWords, column = row + 5u + part * 5u;
    uint lane = gl_LocalInvocationIndex;
    ivec2 pixel = roiPixels[point];
    ivec2 full = textureSize(receiverDepth,0);
    uint phase = frame.counts.w & 255u;
    bool scheduled;
    uint ordinal = uint(max(0.0,frame.jitter.z));
    if (frame.jitter.z < 0.0) scheduled = false;
    else if (frame.jitter.z > 0.0) scheduled = roiOrdinal(ordinal);
    else scheduled = phase == 0u || roiPhase(phase);

    uint status = 1u;
    float depth = 0.0;
    vec3 rawNormal = vec3(0), n = vec3(0), origin = vec3(0);
    if (!scheduled) status = 4u;
    else if (any(notEqual(full,ivec2(1920,1080))) || any(notEqual(full,textureSize(receiverNormal,0)))) status = 3u;
    else {
        depth = texelFetch(receiverDepth,pixel,0).r;
        rawNormal = texelFetch(receiverNormal,pixel,0).xyz;
        vec2 uv = (vec2(pixel)+0.5)/vec2(full);
        vec2 ndc = vec2(uv.x*2.0-1.0,1.0-uv.y*2.0) - frame.jitter.xy;
        vec4 h = frame.inverseViewProjection * vec4(ndc,depth,1);
        n = normalize(rawNormal*2.0-1.0);
        origin = h.xyz/h.w + n*0.0002;
        if (depth >= 1.0) status = 2u;
        else if (frame.counts.z == 0u || !roi_lightSceneAvailable(worldLights.header.z == 1u) ||
                 isnan(depth) || isinf(depth) || depth < 0.0 || h.w == 0.0 ||
                 any(isnan(origin)) || any(isinf(origin)) || any(isnan(n)) || any(isinf(n)) || dot(n,n) < 0.5) status = 3u;
    }
    if (lane == 0u && part == 0u) {
        work.state[row] = 0xE1C00000u | (point << 8u) | status;
        work.state[row+1u] = uint(pixel.x) | (uint(pixel.y) << 16u);
        work.state[row+2u] = floatBitsToUint(depth);
        work.state[row+3u] = packUnorm4x8(vec4(rawNormal,0));
        work.state[row+4u] = (ordinal << 9u) | (frame.counts.w & 511u);
    }
    vec4 sum = vec4(0);
    roiSunUnknown = 0u;
    if (status == 1u) {
        GeometryNode root = geometryTop.data[0];
        float farT = length(max(abs(root.hi.xyz-origin),abs(root.lo.xyz-origin))) + 0.01;
        vec3 tangent = normalize(cross(abs(n.y)<0.9 ? vec3(0,1,0) : vec3(1,0,0),n));
        vec3 bitangent = cross(n,tangent);
        uint replicate = part >> 1u;
        uint first = (part & 1u)*perPart;
        uint seed = roiHash(0x6e4c871bu ^ point*0x9e3779b9u ^ replicate*0x85ebca6bu);
        uint scramble = roiHash(seed^0xcaf76d01u);
        float angleShift = roiUnit(roiHash(seed^0x82ef39b5u));
        vec2 skyShift = vec2(roiUnit(roiHash(seed^0xbd764ea9u)),roiUnit(roiHash(seed^0x2790bc55u)));
        for (uint s=first+lane; s<first+perPart; s+=64u) {
            float radial = (float(s)+roiUnit(roiHash(seed^s^0x907ef7a1u)))/4096.0;
            float angle = fract(roiUnit(bitfieldReverse(s)^scramble)+angleShift) * (2.0*bouncePi);
            vec3 ray = n*sqrt(max(0.0,1.0-radial)) + sqrt(radial)*(tangent*cos(angle)+bitangent*sin(angle));
            vec2 skyXi = fract(vec2(roiRadicalInverse(s+1u,3u),roiRadicalInverse(s+1u,5u))+skyShift);
            sum += roi_incidentRadiance(origin,ray,farT,skyXi);
        }
    }
    roiSums[lane] = sum;
    roiUnknowns[lane] = roiSunUnknown;
    barrier();
    for (uint d=32u; d>0u; d>>=1u) {
        if (lane<d) {
            roiSums[lane] += roiSums[lane+d];
            roiUnknowns[lane] += roiUnknowns[lane+d];
        }
        barrier();
    }
    if (lane == 0u) {
        uvec4 bits = floatBitsToUint(roiSums[0] * vec4(vec3(bouncePi),1.0) / float(perPart));
        work.state[column] = bits.x;
        work.state[column+1u] = bits.y;
        work.state[column+2u] = bits.z;
        work.state[column+3u] = bits.w;
        work.state[column+4u] = 0xA7000000u | (point << 18u) | (part << 16u) | min(roiUnknowns[0],65535u);
    }
}
