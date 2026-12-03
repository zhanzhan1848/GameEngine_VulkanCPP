#include <metal_stdlib>
using namespace metal;

struct Particle { float px,py,pz,vx,vy,vz,massKg; };
struct CoupledParams {
    float4 metadata0; // initial surface, spacing, particle radius, drag rate
    float4 metadata1; // dt, water density, gravity x/y
    float4 metadata2; // gravity z, sphere radius, mass, previous local waterline
    float4 spherePosition;
    float4 sphereVelocity;
    float4 previousSpherePosition;
    float4 contactImpulse;
    uint4 counts;
};
static float oneMinusExpNeg(float x) {
    return x <= 0.125f ? x * (1.0f + x * (-0.5f + x * (1.0f/6.0f + x * (-1.0f/24.0f +
        x * (1.0f/120.0f - x * (1.0f/720.0f)))))) : 1.0f - exp(-x);
}
static float quantizeCouplingImpulse(float value) {
    const float scaled=value*65536.0f;
    const float rounded=scaled>=0.0f?floor(scaled+0.5f):-floor(-scaled+0.5f);
    return rounded*(1.0f/65536.0f);
}
static float quantizeCouplingDeltaVelocity(float value) {
    const float scaled=value*262144.0f;
    const float rounded=scaled>=0.0f?floor(scaled+0.5f):-floor(-scaled+0.5f);
    return rounded*(1.0f/262144.0f);
}
static uint waterSurfaceSector(float dx,float dz) {
    constexpr float tan30=0.57735026919f,tan60=1.73205080757f;
    if(dz==0.0f)return dx<0.0f?6u:0u;
    if(dx==0.0f)return dz>0.0f?3u:9u;
    const float ax=abs(dx),az=abs(dz);
    if(dx>0.0f&&dz>0.0f)return az<ax*tan30?0u:(az<ax*tan60?1u:2u);
    if(dx<0.0f&&dz>0.0f)return ax<az*tan30?3u:(ax<az*tan60?4u:5u);
    if(dx<0.0f&&dz<0.0f)return az<ax*tan30?6u:(az<ax*tan60?7u:8u);
    return ax<az*tan30?9u:(ax<az*tan60?10u:11u);
}
static uint couplingDistanceKey(float distanceSquared) {
    const float scaled=distanceSquared*1048576.0f;
    const uint base=uint(scaled);
    return base+(scaled-float(base)>=0.5f?1u:0u);
}

kernel void fluid_coupled_sphere_step(device const Particle* input [[buffer(0)]],
                                      device Particle* water [[buffer(1)]],
                                      constant CoupledParams& params [[buffer(2)]],
                                      device float* state [[buffer(3)]],
                                      uint lane [[thread_position_in_grid]]) {
    if (lane != 0u) return;
    const uint count = params.counts.x;
    const float3 center = params.spherePosition.xyz;
    const float3 velocity = params.sphereVelocity.xyz;
    const float radius = params.metadata2.y;
    const float mass = params.metadata2.z;
    const float spacing = params.metadata0.y;
    const float particleRadius = params.metadata0.z;
    const float initialSurface = params.metadata0.x;
    const float dt = params.metadata1.x;
    const float density = params.metadata1.y;
    const float3 gravity = float3(params.metadata1.z, params.metadata1.w, params.metadata2.x);

    float sectorHeights[12];
    for (uint i=0u;i<12u;++i) sectorHeights[i]=-INFINITY;
    const float inner=radius+0.5*spacing, outer=2.5*radius+spacing;
    for (uint i=0u;i<count;++i) {
        const Particle p=input[i];
        const float2 horizontal=float2(p.px-center.x,p.pz-center.z);
        const float distance2=dot(horizontal,horizontal);
        if (distance2<inner*inner || distance2>outer*outer || p.py>initialSurface+0.20) continue;
        const uint sector=waterSurfaceSector(horizontal.x,horizontal.y);
        sectorHeights[sector]=max(sectorHeights[sector],p.py);
    }
    float valid[12]; uint validCount=0u;
    for(uint i=0u;i<12u;++i) if(isfinite(sectorHeights[i])) valid[validCount++]=sectorHeights[i]+particleRadius;
    for(uint i=1u;i<validCount;++i) { float item=valid[i]; uint j=i; while(j>0u && valid[j-1u]>item){valid[j]=valid[j-1u];--j;} valid[j]=item; }
    float surface=params.metadata2.w;
    const bool hasSurface=validCount>=4u;
    if(hasSurface) surface=clamp(valid[validCount/2u],particleRadius,initialSurface+0.20);

    float3 waterVelocity=float3(0.0); float velocityWeight=0.0;
    const float velocityReach=radius+2.0*spacing, velocityReach2=velocityReach*velocityReach;
    for(uint i=0u;i<count;++i) {
        const Particle p=input[i]; const float3 delta=float3(p.px,p.py,p.pz)-center;
        const float distance2=dot(delta,delta); if(distance2>velocityReach2) continue;
        const float weight=p.massKg*exp(-distance2/(0.5*velocityReach2));
        waterVelocity+=float3(p.vx,p.vy,p.vz)*weight; velocityWeight+=weight;
    }
    if(velocityWeight>1.0e-8) waterVelocity*=1.0/velocityWeight;

    float submerged=0.0;
    if(hasSurface) {
        const float cap=clamp(surface-(center.y-radius),0.0,2.0*radius);
        const float volume=(4.0/3.0)*3.14159265359*radius*radius*radius;
        submerged=3.14159265359*cap*cap*(radius-cap/3.0)/volume;
    }
    const float volume=(4.0/3.0)*3.14159265359*radius*radius*radius;
    const float upward=hasSurface ? density*volume*submerged*length(gravity)*dt : 0.0;
    const float drag=hasSurface ? oneMinusExpNeg(params.metadata0.w*dt*submerged) : 0.0;
    float3 bodyImpulse=float3(0.0,upward,0.0)+(waterVelocity-velocity)*(mass*drag);
    bodyImpulse=float3(quantizeCouplingImpulse(bodyImpulse.x),quantizeCouplingImpulse(bodyImpulse.y),
                       quantizeCouplingImpulse(bodyImpulse.z));

    const float reach=radius+2.5*spacing, reach2=reach*reach;
    const float3 reactionCenter=params.previousSpherePosition.xyz;
    const float previousSurface=params.metadata2.w;
    const uint reachKey=couplingDistanceKey(reach2);
    uint bestDistanceKey[64]; uint bestIndex[64];
    for(uint i=0u;i<64u;++i){bestDistanceKey[i]=0xffffffffu;bestIndex[i]=0xffffffffu;}
    for(uint i=0u;i<count;++i) {
        const Particle p=input[i]; const float3 delta=float3(p.px,p.py,p.pz)-reactionCenter;
        const float distance2=dot(delta,delta);
        const uint distanceKey=couplingDistanceKey(distance2);
        if(distanceKey>reachKey || p.py>previousSurface+particleRadius) continue;
        uint insertion=64u;
        for(uint j=0u;j<64u;++j) if(distanceKey<bestDistanceKey[j] || (distanceKey==bestDistanceKey[j] && i<bestIndex[j])) {insertion=j;break;}
        if(insertion<64u) {
            for(uint j=63u;j>insertion;--j){bestDistanceKey[j]=bestDistanceKey[j-1u];bestIndex[j]=bestIndex[j-1u];}
            bestDistanceKey[insertion]=distanceKey;bestIndex[insertion]=i;
        }
    }
    float weightSum=0.0, weights[64]; uint participants=0u;
    for(uint i=0u;i<64u && bestIndex[i]!=0xffffffffu;++i) {
        const float quantizedDistanceSquared=float(bestDistanceKey[i])*(1.0f/1048576.0f);
        float weight=input[bestIndex[i]].massKg*max(0.02,1.0-sqrt(quantizedDistanceSquared)/reach);
        weights[i]=weight; weightSum+=weight; participants=i+1u;
    }
    if (participants == 0u || weightSum <= 1.0e-8) bodyImpulse=float3(0.0);
    float3 appliedWaterImpulse=float3(0.0);
    for(uint i=0u;i<count;++i) water[i]=input[i];
    if(weightSum>1.0e-8) for(uint i=0u;i<participants;++i) {
        const uint index=bestIndex[i]; const float impulseScale=-weights[i]/weightSum;
        const float3 impulse=bodyImpulse*impulseScale;
        Particle p=water[index];
        float3 deltaVelocity=impulse*(1.0/p.massKg);
        deltaVelocity=float3(quantizeCouplingDeltaVelocity(deltaVelocity.x),
                             quantizeCouplingDeltaVelocity(deltaVelocity.y),
                             quantizeCouplingDeltaVelocity(deltaVelocity.z));
        p.vx+=deltaVelocity.x; p.vy+=deltaVelocity.y; p.vz+=deltaVelocity.z;
        water[index]=p; appliedWaterImpulse+=deltaVelocity*p.massKg;
    }
    float3 totalBodyImpulse=params.contactImpulse.xyz+(-1.0*appliedWaterImpulse);
    float3 bodyVelocity=velocity+totalBodyImpulse*(1.0/mass);
    bodyVelocity=float3(quantizeCouplingDeltaVelocity(bodyVelocity.x),
                        quantizeCouplingDeltaVelocity(bodyVelocity.y),
                        quantizeCouplingDeltaVelocity(bodyVelocity.z));
    totalBodyImpulse=(bodyVelocity-velocity)*mass;
    state[0]=center.x;state[1]=center.y;state[2]=center.z;
    state[3]=bodyVelocity.x;state[4]=bodyVelocity.y;state[5]=bodyVelocity.z;
    state[6]=totalBodyImpulse.x*(1.0/dt);state[7]=totalBodyImpulse.y*(1.0/dt);state[8]=totalBodyImpulse.z*(1.0/dt);
    state[9]=appliedWaterImpulse.x-params.contactImpulse.x;
    state[10]=appliedWaterImpulse.y-params.contactImpulse.y;
    state[11]=appliedWaterImpulse.z-params.contactImpulse.z;
    state[12]=radius;state[13]=mass;state[14]=center.y-radius;state[15]=surface;
    state[16]=submerged;
    state[17]=0.0;state[18]=0.0;state[19]=0.0;
}
