// Complete opaque scene, projected into the primary sun basis.
layout(set=0,binding=WORLD_CSM_BINDING,std430) readonly buffer WorldSunShadow {
    uvec4 owner; // snapshot index, full entity ID, cascade count, signature
    mat4 vp[4];
    vec4 bounds[]; // optional conservative depth intervals for each opaque projected cell
} worldSun;

// Uncertain projected candidates can use their original local triangle and
// inverse instance transform. This is the directional opaque segment test
// with the same world t scaling and endpoint uncertainty as OpaqueSegment.
int worldSunOriginalTriangle(vec3 origin, vec3 scaled, float farT, uint id) {
    uint ids=floatBitsToUint(worldSun.bounds[2].w);
    if(ids==0u || ids+id/2u>=uint(worldSun.bounds.length())) return -1;
    uvec4 pair=floatBitsToUint(worldSun.bounds[ids+id/2u]);
    uvec2 entry=(id&1u)==0u ? pair.xy : pair.zw;
    if(entry.x>=geometryInstances.data.length() || entry.y>=geometryTriangles.data.length()) return -1;
    GeometryInstance inst=geometryInstances.data[entry.x];
    GeometryTriangle tri=geometryTriangles.data[entry.y];
    vec3 o=vec3(dot(inst.inverse0,vec4(origin,1)),dot(inst.inverse1,vec4(origin,1)),dot(inst.inverse2,vec4(origin,1)));
    vec3 d=vec3(dot(inst.inverse0.xyz,scaled),dot(inst.inverse1.xyz,scaled),dot(inst.inverse2.xyz,scaled));
    float u,v,t;
    int intersection=environmentTriangleHit(tri,o,d,0.,farT,u,v,t);
    if(intersection<0)return -1;
    if(intersection==0)return 1;
    return t<=2e-5 || t>=farT-2e-5 ? -1 : 0;
}

int worldSunBoundVisibility(vec3 receiver,vec3 towardLight) {
    if (worldSun.bounds.length()<5) return -1;
    vec3 p=receiver-worldSun.bounds[4].xyz;
    vec4 grid=worldSun.bounds[3];
    vec2 q=(vec2(dot(p,worldSun.bounds[0].xyz),dot(p,worldSun.bounds[1].xyz))-
            vec2(worldSun.bounds[0].w,worldSun.bounds[1].w))/grid.xy;
    if(any(isnan(q)) || any(isinf(q)) || any(lessThan(q,vec2(0))) || any(greaterThanEqual(q,vec2(grid.z)))) return -1;
    ivec2 cell=ivec2(floor(q));
    int first=5+2*(int(grid.z)*cell.y+cell.x);
    if(first+1>=worldSun.bounds.length()) return -1;
    vec2 f=fract(q);
    vec4 weights=vec4((1.-f.x)*(1.-f.y),f.x*(1.-f.y),(1.-f.x)*f.y,f.x*f.y);
    float z=dot(p,worldSun.bounds[2].xyz);
    if (z>dot(worldSun.bounds[first],weights)+grid.w) return 1;
    if (z<dot(worldSun.bounds[first+1],weights)-grid.w) return 0;
    int cells=int(grid.z)*int(grid.z);
    int triangleStart=5+3*cells;
    uint indexStart=floatBitsToUint(worldSun.bounds[4].w);
    if (indexStart==0u || triangleStart>=worldSun.bounds.length()) return -1;
    vec4 range=worldSun.bounds[5+2*cells+cell.y*int(grid.z)+cell.x];
    if(range.x<0.) return -1;
    uint firstIndex=floatBitsToUint(range.x);
    bool uncertain=false;
    GeometryNode root=geometryTop.data[0];
    float radius=length(max(abs(root.lo.xyz-receiver),abs(root.hi.xyz-receiver)));
    float farT=radius+max(.001,radius*1e-5);
    float metresPerT=max(1.,farT/32.);
    vec3 scaled=(towardLight/length(towardLight))*metresPerT;
    float segmentEnd=farT/metresPerT+1e-5;
    float uvError=grid.w/min(grid.x,grid.y);
    for(uint i=0u;i<uint(range.y);++i) {
        uint offset=firstIndex+i;
        uint id=floatBitsToUint(worldSun.bounds[indexStart+offset/4u][offset%4u]);
        int t=triangleStart+3*int(id);
        vec4 a=worldSun.bounds[t];
        if(a.w+grid.w<z) break;
        vec4 e1=worldSun.bounds[t+1],e2=worldSun.bounds[t+2];
        vec2 d=q-a.xy, bc=e2.xy-e1.xy;
        float edge2=max(dot(e1.xy,e1.xy),max(dot(e2.xy,e2.xy),dot(bc,bc)));
        // Projected needles and grazing faces cannot certify a miss. The
        // original 3D scene query retains their full geometric precision.
        if(e2.w<=max(1e-12,edge2*.001)) {
            int actual=worldSunOriginalTriangle(receiver,scaled,segmentEnd,id);
            if(actual==0)return 0;
            uncertain=uncertain || actual<0;
            continue;
        }
        float zHit=a.z+dot(d,vec2(e1.z,e2.z));
        float slack=e1.w+grid.w;
        if(e2.w>1e-12 && zHit+slack<z)continue;
        vec2 fromB=d-e1.xy;
        vec3 sides=vec3(e1.x*d.y-e1.y*d.x,d.x*e2.y-d.y*e2.x,
                         bc.x*fromB.y-bc.y*fromB.x);
        vec3 l1=vec3(abs(e1.x)+abs(e1.y),abs(e2.x)+abs(e2.y),abs(bc.x)+abs(bc.y));
        float rounding=16.*1.1920929e-7*(max(length(d),length(fromB))+sqrt(edge2)+1.);
        vec3 errors=(uvError+rounding)*l1;
        if(any(lessThan(sides,-errors))) continue;
        if(e2.w>1e-12 && all(greaterThan(sides,errors)) && zHit-slack>z) return 0;
        int actual=worldSunOriginalTriangle(receiver,scaled,segmentEnd,id);
        if(actual==0)return 0;
        uncertain=uncertain || actual<0;
    }
    return uncertain ? -1 : 1;
}

bool worldSunOwner(uint index,WorldLightRecord light) {
    return worldSun.owner.w==0x43534d31u && worldSun.owner.x==index && worldSun.owner.y==light.identity.x;
}
