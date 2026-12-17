ByteAddressBuffer coordinates : register(t0);
RWByteAddressBuffer samples : register(u1);
ByteAddressBuffer parameterBuffer : register(t2);

float4 LoadFloat4(ByteAddressBuffer buffer, uint offset) {
    return asfloat(buffer.Load4(offset));
}

[numthreads(64, 1, 1)]
void main(uint3 dispatchId : SV_DispatchThreadID) {
    uint index = dispatchId.x;
    uint4 counts = parameterBuffer.Load4(224);
    if (index >= counts.x) return;
    float4 metadata = LoadFloat4(parameterBuffer, 0);
    float depth=metadata.x, flowX=metadata.y, flowZ=metadata.z, time=metadata.w;
    float2 coordinate=asfloat(coordinates.Load2(index*8u));
    float x=coordinate.x,z=coordinate.y;
    float2 current=float2(flowX,flowZ),gradientX=0.0,gradientZ=0.0;
    if(counts.y!=0u){
        float4 bounds=LoadFloat4(parameterBuffer,16);
        float width=bounds.y-bounds.x,height=bounds.w-bounds.z;
        float s=saturate((x-bounds.x)/width),t=saturate((z-bounds.z)/height);
        [unroll]for(uint component=0u;component<2u;++component){
            float a=LoadFloat4(parameterBuffer,32)[component];
            float b=LoadFloat4(parameterBuffer,48)[component];
            float c=LoadFloat4(parameterBuffer,64)[component];
            float d=LoadFloat4(parameterBuffer,80)[component];
            current[component]+=lerp(lerp(a,b,s),lerp(c,d,s),t);
            if(x>=bounds.x&&x<=bounds.y)gradientX[component]=lerp(b-a,d-c,t)/width;
            if(z>=bounds.z&&z<=bounds.w)gradientZ[component]=lerp(c-a,d-b,s)/height;
        }
    }
    float3 position=float3(x,0,z),velocity=0.0;
    float dxx=1,dxz=0,dzx=0,dzz=1,dyx=0,dyz=0,totalSteepness=0;
    [loop]for(uint i=0u;i<counts.z;++i){
        float4 wave=LoadFloat4(parameterBuffer,96u+i*16u);
        float4 info=LoadFloat4(parameterBuffer,160u+i*16u);
        float2 direction=normalize(wave.zw);
        float k=6.28318530718/wave.x;
        float omega=sqrt(9.81*k*tanh(k*depth))+k*dot(current,direction);
        float phase=k*dot(float2(x,z),direction)-omega*time+info.y;
        float c=cos(phase),sn=sin(phase),a=wave.y,b=info.x*a;
        totalSteepness+=b*k;
        if(totalSteepness>=1.0)return;
        position+=float3(b*direction.x*c,a*sn,b*direction.y*c);
        velocity+=float3(omega*b*direction.x*sn,-omega*a*c,omega*b*direction.y*sn);
        float phaseX=k*(direction.x-time*dot(gradientX,direction));
        float phaseZ=k*(direction.y-time*dot(gradientZ,direction));
        dxx-=b*direction.x*phaseX*sn;dxz-=b*direction.x*phaseZ*sn;
        dzx-=b*direction.y*phaseX*sn;dzz-=b*direction.y*phaseZ*sn;
        dyx+=a*phaseX*c;dyz+=a*phaseZ*c;
    }
    float3 normal=normalize(float3(dyz*dzx-dzz*dyx,dzz*dxx-dxz*dzx,dxz*dyx-dxx*dyz));
    uint output=index*36u;
    samples.Store(output+0u,asuint(position.x));samples.Store(output+4u,asuint(position.y));samples.Store(output+8u,asuint(position.z));
    samples.Store(output+12u,asuint(normal.x));samples.Store(output+16u,asuint(normal.y));samples.Store(output+20u,asuint(normal.z));
    samples.Store(output+24u,asuint(velocity.x));samples.Store(output+28u,asuint(velocity.y));samples.Store(output+32u,asuint(velocity.z));
}
