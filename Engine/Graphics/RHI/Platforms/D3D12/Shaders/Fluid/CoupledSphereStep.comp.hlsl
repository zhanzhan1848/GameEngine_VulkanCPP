struct Particle { float px,py,pz,vx,vy,vz,massKg; };
ByteAddressBuffer inputParticles : register(t0);
RWByteAddressBuffer outputParticles : register(u1);
ByteAddressBuffer parameterBuffer : register(t2);
RWByteAddressBuffer state : register(u3);
static const float PI=3.14159265359;

float LoadFloat(ByteAddressBuffer buffer,uint offset){return asfloat(buffer.Load(offset));}
float4 LoadFloat4(ByteAddressBuffer buffer,uint offset){return asfloat(buffer.Load4(offset));}
float OneMinusExpNeg(float x){return x<=0.125?x*(1.0+x*(-0.5+x*(1.0/6.0+x*(-1.0/24.0+x*(1.0/120.0-x*(1.0/720.0)))))):1.0-exp(-x);}
float QuantizeCouplingImpulse(float value){float scaled=value*65536.0;float rounded=scaled>=0.0?floor(scaled+0.5):-floor(-scaled+0.5);return rounded*(1.0/65536.0);}
float QuantizeCouplingDeltaVelocity(float value){float scaled=value*262144.0;float rounded=scaled>=0.0?floor(scaled+0.5):-floor(-scaled+0.5);return rounded*(1.0/262144.0);}
uint WaterSurfaceSector(float dx,float dz){const float tan30=0.57735026919,tan60=1.73205080757;
 if(dz==0.0)return dx<0.0?6u:0u;if(dx==0.0)return dz>0.0?3u:9u;float ax=abs(dx),az=abs(dz);
 if(dx>0.0&&dz>0.0)return az<ax*tan30?0u:(az<ax*tan60?1u:2u);
 if(dx<0.0&&dz>0.0)return ax<az*tan30?3u:(ax<az*tan60?4u:5u);
 if(dx<0.0&&dz<0.0)return az<ax*tan30?6u:(az<ax*tan60?7u:8u);return ax<az*tan30?9u:(ax<az*tan60?10u:11u);}
uint CouplingDistanceKey(float distanceSquared){float scaled=distanceSquared*1048576.0;uint base=(uint)scaled;return base+(scaled-(float)base>=0.5?1u:0u);}
Particle LoadParticle(uint index){
    uint offset=index*28u;
    Particle p;
    p.px=LoadFloat(inputParticles,offset+0u);p.py=LoadFloat(inputParticles,offset+4u);p.pz=LoadFloat(inputParticles,offset+8u);
    p.vx=LoadFloat(inputParticles,offset+12u);p.vy=LoadFloat(inputParticles,offset+16u);p.vz=LoadFloat(inputParticles,offset+20u);
    p.massKg=LoadFloat(inputParticles,offset+24u);return p;
}
void StoreParticle(uint index,Particle p){
    uint offset=index*28u;
    outputParticles.Store(offset+0u,asuint(p.px));outputParticles.Store(offset+4u,asuint(p.py));outputParticles.Store(offset+8u,asuint(p.pz));
    outputParticles.Store(offset+12u,asuint(p.vx));outputParticles.Store(offset+16u,asuint(p.vy));outputParticles.Store(offset+20u,asuint(p.vz));
    outputParticles.Store(offset+24u,asuint(p.massKg));
}
void StoreState(uint index,float value){state.Store(index*4u,asuint(value));}

[numthreads(1,1,1)]
void main(uint3 dispatchId:SV_DispatchThreadID){
 float4 metadata0=LoadFloat4(parameterBuffer,0u),metadata1=LoadFloat4(parameterBuffer,16u),metadata2=LoadFloat4(parameterBuffer,32u);
 float4 spherePosition=LoadFloat4(parameterBuffer,48u),sphereVelocity=LoadFloat4(parameterBuffer,64u);
 uint count=parameterBuffer.Load(112u);float3 center=spherePosition.xyz,velocity=sphereVelocity.xyz;
 float radius=metadata2.y,mass=metadata2.z,spacing=metadata0.y,particleRadius=metadata0.z;
 float initialSurface=metadata0.x,dt=metadata1.x,density=metadata1.y;
 float3 gravity=float3(metadata1.z,metadata1.w,metadata2.x);
 float sectorHeights[12];[unroll]for(uint i=0;i<12;i++)sectorHeights[i]=-3.402823466e+38;
 float inner=radius+0.5*spacing,outer=2.5*radius+spacing;
 [loop]for(uint i=0;i<count;i++){Particle p=LoadParticle(i);float2 d=float2(p.px-center.x,p.pz-center.z);float d2=dot(d,d);
  if(d2<inner*inner||d2>outer*outer||p.py>initialSurface+0.20)continue;
  uint sector=WaterSurfaceSector(d.x,d.y);sectorHeights[sector]=max(sectorHeights[sector],p.py);}
 float valid[12];uint validCount=0;[unroll]for(uint i=0;i<12;i++)if(sectorHeights[i]>-3.0e+38)valid[validCount++]=sectorHeights[i]+particleRadius;
 [loop]for(uint i=1;i<validCount;i++){float item=valid[i];uint j=i;[loop]while(j>0&&valid[j-1]>item){valid[j]=valid[j-1];--j;}valid[j]=item;}
 float surface=metadata2.w;bool hasSurface=validCount>=4;if(hasSurface)surface=clamp(valid[validCount/2],particleRadius,initialSurface+0.20);
 float3 waterVelocity=0;float velocityWeight=0;float velocityReach=radius+2*spacing,velocityReach2=velocityReach*velocityReach;
 [loop]for(uint i=0;i<count;i++){Particle p=LoadParticle(i);float3 d=float3(p.px,p.py,p.pz)-center;float d2=dot(d,d);if(d2>velocityReach2)continue;
  float w=p.massKg*exp(-d2/(0.5*velocityReach2));waterVelocity+=float3(p.vx,p.vy,p.vz)*w;velocityWeight+=w;}
 if(velocityWeight>1.0e-8)waterVelocity*=1.0/velocityWeight;
 float submerged=0;if(hasSurface){float cap=clamp(surface-(center.y-radius),0,2*radius);float volume=(4.0/3.0)*PI*radius*radius*radius;submerged=PI*cap*cap*(radius-cap/3.0)/volume;}
 float volume=(4.0/3.0)*PI*radius*radius*radius;float upward=hasSurface?density*volume*submerged*length(gravity)*dt:0;
 float drag=hasSurface?OneMinusExpNeg(metadata0.w*dt*submerged):0;float3 bodyImpulse=float3(0,upward,0)+(waterVelocity-velocity)*(mass*drag);
 bodyImpulse=float3(QuantizeCouplingImpulse(bodyImpulse.x),QuantizeCouplingImpulse(bodyImpulse.y),QuantizeCouplingImpulse(bodyImpulse.z));
 float reach=radius+2.5*spacing,reach2=reach*reach;uint reachKey=CouplingDistanceKey(reach2);float3 reactionCenter=LoadFloat4(parameterBuffer,80u).xyz;
 float previousSurface=metadata2.w;uint bestDistanceKey[64];uint bestIndex[64];
 [unroll]for(uint i=0;i<64;i++){bestDistanceKey[i]=0xffffffffu;bestIndex[i]=0xffffffffu;}
 [loop]for(uint i=0;i<count;i++){Particle p=LoadParticle(i);float3 d=float3(p.px,p.py,p.pz)-reactionCenter;float d2=dot(d,d);uint distanceKey=CouplingDistanceKey(d2);if(distanceKey>reachKey||p.py>previousSurface+particleRadius)continue;
  uint insertion=64;[unroll]for(uint j=0;j<64;j++)if(distanceKey<bestDistanceKey[j]||(distanceKey==bestDistanceKey[j]&&i<bestIndex[j])){insertion=j;break;}
  if(insertion<64){[loop]for(uint j=63;j>insertion;j--){bestDistanceKey[j]=bestDistanceKey[j-1];bestIndex[j]=bestIndex[j-1];}bestDistanceKey[insertion]=distanceKey;bestIndex[insertion]=i;}}
 float weights[64];float weightSum=0;uint participants=0;[unroll]for(uint i=0;i<64;i++){if(bestIndex[i]==0xffffffffu)break;float distanceSquared=(float)bestDistanceKey[i]*(1.0/1048576.0);float w=LoadParticle(bestIndex[i]).massKg*max(0.02,1-sqrt(distanceSquared)/reach);weights[i]=w;weightSum+=w;participants=i+1;}
 if(participants==0||weightSum<=1.0e-8)bodyImpulse=0;
 [loop]for(uint i=0;i<count;i++)StoreParticle(i,LoadParticle(i));float3 reaction=0;
 if(weightSum>1.0e-8)[loop]for(uint i=0;i<participants;i++){uint index=bestIndex[i];float impulseScale=-weights[i]/weightSum;float3 impulse=bodyImpulse*impulseScale;Particle p=LoadParticle(index);
  float3 deltaVelocity=impulse*(1.0/p.massKg);deltaVelocity=float3(QuantizeCouplingDeltaVelocity(deltaVelocity.x),QuantizeCouplingDeltaVelocity(deltaVelocity.y),QuantizeCouplingDeltaVelocity(deltaVelocity.z));
  p.vx+=deltaVelocity.x;p.vy+=deltaVelocity.y;p.vz+=deltaVelocity.z;StoreParticle(index,p);reaction+=deltaVelocity*p.massKg;}
 float3 totalBodyImpulse=LoadFloat4(parameterBuffer,96u).xyz+(-reaction);float3 bodyVelocity=velocity+totalBodyImpulse*(1.0/mass);
 bodyVelocity=float3(QuantizeCouplingDeltaVelocity(bodyVelocity.x),QuantizeCouplingDeltaVelocity(bodyVelocity.y),QuantizeCouplingDeltaVelocity(bodyVelocity.z));
 totalBodyImpulse=(bodyVelocity-velocity)*mass;
 StoreState(0,center.x);StoreState(1,center.y);StoreState(2,center.z);StoreState(3,bodyVelocity.x);StoreState(4,bodyVelocity.y);StoreState(5,bodyVelocity.z);
 StoreState(6,totalBodyImpulse.x*(1.0/dt));StoreState(7,totalBodyImpulse.y*(1.0/dt));StoreState(8,totalBodyImpulse.z*(1.0/dt));
 float3 totalWaterReaction=reaction-LoadFloat4(parameterBuffer,96u).xyz;StoreState(9,totalWaterReaction.x);StoreState(10,totalWaterReaction.y);StoreState(11,totalWaterReaction.z);
 StoreState(12,radius);StoreState(13,mass);StoreState(14,center.y-radius);StoreState(15,surface);StoreState(16,submerged);StoreState(17,0.0);StoreState(18,0.0);StoreState(19,0.0);
}
