// SMAT v1. Surface and BVH consumers use the same repeat/bilinear mip-zero
// filter, including sRGB decoding before interpolation. Alpha is linear.
uint surfaceRecord(uint id) {
    uint n=uint(SURFACE_WORDS.length());
    if (n<4u || SURFACE_WORDS[n-4u]!=0x534d4154u || SURFACE_WORDS[n-3u]!=1u ||
        id>=SURFACE_WORDS[n-2u]) return 0u;
    uint index=SURFACE_WORDS[n-1u]+12u*id;
    return index+12u<=n-4u && (SURFACE_WORDS[index]&1u)!=0u ? index : 0u;
}
vec4 surfaceTexel(uint offset, ivec2 pixel, ivec2 size) {
    ivec2 p=(pixel%size+size)%size;
    vec4 color=unpackUnorm4x8(SURFACE_WORDS[offset+uint(p.y*size.x+p.x)]);
    color.rgb=mix(color.rgb/12.92,pow((color.rgb+.055)/1.055,vec3(2.4)),greaterThan(color.rgb,vec3(.04045)));
    return color;
}
vec4 surfaceTexture(uint field,vec2 uv) {
    uint offset=SURFACE_WORDS[field];
    ivec2 size=ivec2(SURFACE_WORDS[field+1u],SURFACE_WORDS[field+2u]);
    if (any(equal(size,ivec2(0)))) return vec4(1.0);
    vec2 pixel=fract(uv)*vec2(size)-.5;
    ivec2 p=ivec2(floor(pixel)); vec2 w=fract(pixel);
    return mix(mix(surfaceTexel(offset,p,size),surfaceTexel(offset,p+ivec2(1,0),size),w.x),
               mix(surfaceTexel(offset,p+ivec2(0,1),size),surfaceTexel(offset,p+ivec2(1,1),size),w.x),w.y);
}
bool surfaceCovered(uint record,vec2 uv) {
    return record==0u || (SURFACE_WORDS[record]&2u)==0u ||
        uintBitsToFloat(SURFACE_WORDS[record+4u])*surfaceTexture(record+9u,uv).a>=uintBitsToFloat(SURFACE_WORDS[record+5u]);
}
vec3 surfaceEmission(uint record,vec2 uv,bool front) {
    if (record==0u || (!front && (SURFACE_WORDS[record]&4u)==0u)) return vec3(0.0);
    vec3 factor=uintBitsToFloat(uvec3(SURFACE_WORDS[record+1u],SURFACE_WORDS[record+2u],SURFACE_WORDS[record+3u]));
    return factor*surfaceTexture(record+6u,uv).rgb;
}
