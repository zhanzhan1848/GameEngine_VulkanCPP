// primal:strict-math
struct Particle { px:f32,py:f32,pz:f32,vx:f32,vy:f32,vz:f32,massKg:f32, };
struct Params { metadata0:vec4<f32>,metadata1:vec4<f32>,metadata2:vec4<f32>,spherePosition:vec4<f32>,sphereVelocity:vec4<f32>,previousSpherePosition:vec4<f32>,contactImpulse:vec4<f32>,counts:vec4<u32>, };
@group(0) @binding(0) var<storage,read> inputParticles:array<Particle>;
@group(0) @binding(1) var<storage,read_write> outputParticles:array<Particle>;
@group(0) @binding(2) var<storage,read> params:Params;
@group(0) @binding(3) var<storage,read_write> state:array<f32>;
const PI:f32=3.14159265359;
fn oneMinusExpNeg(x:f32)->f32 {if(x<=0.125){return x*(1.0+x*(-0.5+x*(1.0/6.0+x*(-1.0/24.0+x*(1.0/120.0-x*(1.0/720.0))))));}return 1.0-exp(-x);}
fn quantizeCouplingImpulse(value:f32)->f32 {let scaled=value*65536.0;let rounded=select(-floor(-scaled+0.5),floor(scaled+0.5),scaled>=0.0);return rounded*(1.0/65536.0);}
fn quantizeCouplingDeltaVelocity(value:f32)->f32 {let scaled=value*262144.0;let rounded=select(-floor(-scaled+0.5),floor(scaled+0.5),scaled>=0.0);return rounded*(1.0/262144.0);}
fn waterSurfaceSector(dx:f32,dz:f32)->u32 {let tan30=0.57735026919;let tan60=1.73205080757;
 if(dz==0.0){return select(0u,6u,dx<0.0);}if(dx==0.0){return select(9u,3u,dz>0.0);}let ax=abs(dx);let az=abs(dz);
 if(dx>0.0&&dz>0.0){if(az<ax*tan30){return 0u;}if(az<ax*tan60){return 1u;}return 2u;}
 if(dx<0.0&&dz>0.0){if(ax<az*tan30){return 3u;}if(ax<az*tan60){return 4u;}return 5u;}
 if(dx<0.0&&dz<0.0){if(az<ax*tan30){return 6u;}if(az<ax*tan60){return 7u;}return 8u;}
 if(ax<az*tan30){return 9u;}if(ax<az*tan60){return 10u;}return 11u;}
fn couplingDistanceKey(distanceSquared:f32)->u32 {let scaled=distanceSquared*1048576.0;let base=u32(scaled);return base+select(0u,1u,scaled-f32(base)>=0.5);}
@compute @workgroup_size(1,1,1)
fn main(){
 let count=params.counts.x; let center=params.spherePosition.xyz; let velocity=params.sphereVelocity.xyz;
 let radius=params.metadata2.y; let mass=params.metadata2.z; let spacing=params.metadata0.y;
 let particleRadius=params.metadata0.z; let initialSurface=params.metadata0.x; let dt=params.metadata1.x;
 let density=params.metadata1.y; let gravity=vec3<f32>(params.metadata1.z,params.metadata1.w,params.metadata2.x);
 var sectorHeights:array<f32,12>; for(var i=0u;i<12u;i+=1u){sectorHeights[i]=-3.402823466e+38;}
 let inner=radius+0.5*spacing; let outer=2.5*radius+spacing;
 for(var i=0u;i<count;i+=1u){let p=inputParticles[i];let d=vec2<f32>(p.px-center.x,p.pz-center.z);let d2=dot(d,d);
  if(d2<inner*inner||d2>outer*outer||p.py>initialSurface+0.20){continue;}
  let sector=waterSurfaceSector(d.x,d.y);sectorHeights[sector]=max(sectorHeights[sector],p.py);}
 var valid:array<f32,12>;var validCount=0u;
 for(var i=0u;i<12u;i+=1u){if(sectorHeights[i]>-3.0e+38){valid[validCount]=sectorHeights[i]+particleRadius;validCount+=1u;}}
 for(var i=1u;i<validCount;i+=1u){let item=valid[i];var j=i;loop{if(j==0u||valid[j-1u]<=item){break;}valid[j]=valid[j-1u];j-=1u;}valid[j]=item;}
 var surface=params.metadata2.w;let hasSurface=validCount>=4u;if(hasSurface){surface=clamp(valid[validCount/2u],particleRadius,initialSurface+0.20);}
 var waterVelocity=vec3<f32>(0.0);var velocityWeight=0.0;let velocityReach=radius+2.0*spacing;let velocityReach2=velocityReach*velocityReach;
 for(var i=0u;i<count;i+=1u){let p=inputParticles[i];let d=vec3<f32>(p.px,p.py,p.pz)-center;let d2=dot(d,d);if(d2>velocityReach2){continue;}
  let w=p.massKg*exp(-d2/(0.5*velocityReach2));waterVelocity+=vec3<f32>(p.vx,p.vy,p.vz)*w;velocityWeight+=w;}
 if(velocityWeight>1.0e-8){waterVelocity*=1.0/velocityWeight;}
 var submerged=0.0;if(hasSurface){let cap=clamp(surface-(center.y-radius),0.0,2.0*radius);let volume=(4.0/3.0)*PI*radius*radius*radius;submerged=PI*cap*cap*(radius-cap/3.0)/volume;}
 let volume=(4.0/3.0)*PI*radius*radius*radius;let upward=select(0.0,density*volume*submerged*length(gravity)*dt,hasSurface);
 let drag=select(0.0,oneMinusExpNeg(params.metadata0.w*dt*submerged),hasSurface);var bodyImpulse=vec3<f32>(0.0,upward,0.0)+(waterVelocity-velocity)*(mass*drag);
 bodyImpulse=vec3<f32>(quantizeCouplingImpulse(bodyImpulse.x),quantizeCouplingImpulse(bodyImpulse.y),quantizeCouplingImpulse(bodyImpulse.z));
 let reach=radius+2.5*spacing;let reach2=reach*reach;let reachKey=couplingDistanceKey(reach2);let reactionCenter=params.previousSpherePosition.xyz;let previousSurface=params.metadata2.w;
 var bestDistanceKey:array<u32,64>;var bestIndex:array<u32,64>;
 for(var i=0u;i<64u;i+=1u){bestDistanceKey[i]=0xffffffffu;bestIndex[i]=0xffffffffu;}
 for(var i=0u;i<count;i+=1u){let p=inputParticles[i];let d=vec3<f32>(p.px,p.py,p.pz)-reactionCenter;let d2=dot(d,d);let distanceKey=couplingDistanceKey(d2);if(distanceKey>reachKey||p.py>previousSurface+particleRadius){continue;}
  var insertion=64u;for(var j=0u;j<64u;j+=1u){if(distanceKey<bestDistanceKey[j]||(distanceKey==bestDistanceKey[j]&&i<bestIndex[j])){insertion=j;break;}}
  if(insertion<64u){for(var j=63u;j>insertion;j-=1u){bestDistanceKey[j]=bestDistanceKey[j-1u];bestIndex[j]=bestIndex[j-1u];}bestDistanceKey[insertion]=distanceKey;bestIndex[insertion]=i;}}
 var weights:array<f32,64>;var weightSum=0.0;var participants=0u;
 for(var i=0u;i<64u;i+=1u){if(bestIndex[i]==0xffffffffu){break;}let distanceSquared=f32(bestDistanceKey[i])*(1.0/1048576.0);let w=inputParticles[bestIndex[i]].massKg*max(0.02,1.0-sqrt(distanceSquared)/reach);weights[i]=w;weightSum+=w;participants=i+1u;}
 if(participants==0u||weightSum<=1.0e-8){bodyImpulse=vec3<f32>(0.0);}
 for(var i=0u;i<count;i+=1u){outputParticles[i]=inputParticles[i];}var reaction=vec3<f32>(0.0);
 if(weightSum>1.0e-8){for(var i=0u;i<participants;i+=1u){let index=bestIndex[i];let impulseScale=-weights[i]/weightSum;let impulse=bodyImpulse*impulseScale;var p=outputParticles[index];
  var deltaVelocity=impulse*(1.0/p.massKg);deltaVelocity=vec3<f32>(quantizeCouplingDeltaVelocity(deltaVelocity.x),quantizeCouplingDeltaVelocity(deltaVelocity.y),quantizeCouplingDeltaVelocity(deltaVelocity.z));
  p.vx+=deltaVelocity.x;p.vy+=deltaVelocity.y;p.vz+=deltaVelocity.z;outputParticles[index]=p;reaction+=deltaVelocity*p.massKg;}}
 var totalBodyImpulse=params.contactImpulse.xyz+(-1.0*reaction);var bodyVelocity=velocity+totalBodyImpulse*(1.0/mass);
 bodyVelocity=vec3<f32>(quantizeCouplingDeltaVelocity(bodyVelocity.x),quantizeCouplingDeltaVelocity(bodyVelocity.y),quantizeCouplingDeltaVelocity(bodyVelocity.z));
 totalBodyImpulse=(bodyVelocity-velocity)*mass;
 state[0]=center.x;state[1]=center.y;state[2]=center.z;state[3]=bodyVelocity.x;state[4]=bodyVelocity.y;state[5]=bodyVelocity.z;
 state[6]=totalBodyImpulse.x*(1.0/dt);state[7]=totalBodyImpulse.y*(1.0/dt);state[8]=totalBodyImpulse.z*(1.0/dt);
 let totalWaterReaction=reaction-params.contactImpulse.xyz;state[9]=totalWaterReaction.x;state[10]=totalWaterReaction.y;state[11]=totalWaterReaction.z;
 state[12]=radius;state[13]=mass;state[14]=center.y-radius;state[15]=surface;state[16]=submerged;state[17]=0.0;state[18]=0.0;state[19]=0.0;
}
