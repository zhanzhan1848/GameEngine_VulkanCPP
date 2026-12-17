// The two buffers come from the same immutable material table and completed
// scene snapshot as the TLAS. A short descriptor denotes the legacy opaque scene.
layout(set=0,binding=GI_SURFACE_TABLE_BINDING,std430) readonly buffer WorldSurfaceWords { uint data[]; } hitSurfaces;
layout(set=0,binding=GI_SURFACE_GEOMETRY_BINDING,std430) readonly buffer WorldPrimitiveUVs { uint data[]; } hitGeometry;
#define SURFACE_WORDS hitSurfaces.data
#include "../Nanite/WorldSurfaceMaterial.glsl"
#undef SURFACE_WORDS

uvec2 worldEmitterEndpoint=uvec2(0xffffffffu);
vec2 worldClosestBary;
bool worldClosestFront;

bool worldSurfaceSnapshot() {
    return hitGeometry.data.length()>=4 && hitGeometry.data[0]==0x53555631u;
}
bool worldEmitterExplicit(uint owner) {
    return worldSurfaceSnapshot() && owner<hitGeometry.data[1] && (hitGeometry.data[4u+4u*owner+3u] & 1u)!=0u;
}
uint worldDisplayMeshOwner(uint owner) {
    if (!worldSurfaceSnapshot() || owner>=hitGeometry.data[1]) return owner;
    uint parent=hitGeometry.data[4u+4u*owner+3u] >> 1u;
    return parent!=0u ? parent-1u : owner;
}
bool worldSurfaceUV(uint owner,uint primitive,vec2 bary,out uint record,out vec2 texcoord) {
    record=0u; texcoord=vec2(0);
    if (!worldSurfaceSnapshot()) return true;
    if (owner>=hitGeometry.data[1]) return false;
    uint i=4u+4u*owner;
    if (i+3u>=uint(hitGeometry.data.length())) return false;
    uint id=hitGeometry.data[i];
    record=surfaceRecord(id);
    if (record==0u) return true;
    uint base=hitGeometry.data[i+1u];
    if (primitive>=hitGeometry.data[i+2u] || base==0u) return false;
    uint uv=base+6u*primitive;
    if (uv+5u>=uint(hitGeometry.data.length())) return false;
    vec2 a=uintBitsToFloat(uvec2(hitGeometry.data[uv],hitGeometry.data[uv+1u]));
    vec2 b=uintBitsToFloat(uvec2(hitGeometry.data[uv+2u],hitGeometry.data[uv+3u]));
    vec2 c=uintBitsToFloat(uvec2(hitGeometry.data[uv+4u],hitGeometry.data[uv+5u]));
    vec2 scale=uintBitsToFloat(uvec2(hitSurfaces.data[id*12u+9u],hitSurfaces.data[id*12u+10u]));
    texcoord=(a*(1.0-bary.x-bary.y)+b*bary.x+c*bary.y)*scale;
    return true;
}

int worldHitCoverage(uint owner,uint primitive,vec2 bary) {
    if (!worldSurfaceSnapshot()) return 1;
    uint record; vec2 uv;
    if (!worldSurfaceUV(owner,primitive,bary,record,uv)) return -1;
    return surfaceCovered(record,uv) ? 1 : 0;
}
