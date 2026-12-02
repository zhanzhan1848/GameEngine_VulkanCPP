import {samples} from './cases.js';
// Native snapshots are in world metres, with +Y up and X-fast density cells.
const fullscreenVertex = `#version 300 es
void main() {
    vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
    gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;
const cameraShader = `
uniform vec3 eye, side, up, forward;
uniform vec2 viewport;
uniform float focal;
const float nearZ=.025, farZ=60.;
vec4 projectPoint(vec3 p) {
    vec3 d=p-eye; float z=dot(d,forward);
    return vec4(dot(d,side)*focal*viewport.y/viewport.x,dot(d,up)*focal,
        ((farZ+nearZ)*z-2.*farZ*nearZ)/(farZ-nearZ),z);
}
vec3 cameraRay(vec2 pixel) {
    vec2 ndc=(2.*pixel-viewport)/viewport.y;
    return normalize(forward+(ndc.x*side+ndc.y*up)/focal);
}
`;
const sceneShader = `
uniform vec4 ball;
uniform float floorY, cellSize;
uniform vec2 basinHalfExtent;
uniform int sceneCase;
const vec3 sun=vec3(.46,.79,-.40);
vec3 sky(vec3 d) {
    vec3 base=mix(vec3(.30,.40,.49),vec3(.064,.12,.205),smoothstep(-.02,.68,d.y));
    float panel=pow(max(dot(d,normalize(vec3(-.55,.72,.25))),0.),14.);
    return base+vec3(.67,.75,.77)*panel;
}
float sphereHit(vec3 o,vec3 d) {
    if(ball.w<=0.) return 1.e6;
    vec3 c=o-ball.xyz; float b=dot(c,d), h=b*b-dot(c,c)+ball.w*ball.w;
    if(h<0.) return 1.e6;
    float t=-b-sqrt(h); return t>.0005?t:1.e6;
}
vec3 ballColor(vec3 p,vec3 d) {
    vec3 n=normalize(p-ball.xyz);
    float stripe=1.-smoothstep(.025,.075,abs(n.y+.05));
    vec3 paint=mix(vec3(.91,.36,.085),vec3(.98,.77,.40),stripe);
    float l=max(0.,dot(n,sun));
    float spec=pow(max(dot(n,normalize(sun-d)),0.),54.);
    return paint*(.46+.57*l)+vec3(.82,.78,.65)*spec*.65;
}
vec3 floorColor(vec3 p) {
    if(sceneCase == 4) {
        float depth=mix(.48,.86,clamp((p.y+14.)/14.,0.,1.));
        return mix(vec3(.012,.065,.105),vec3(.018,.22,.30),depth);
    }
    vec2 q=p.xz/cellSize;
    vec2 dist=abs(fract(q+.5)-.5);
    float line=1.-smoothstep(.004,.020,min(dist.x,dist.y));
    float fade=exp(-.028*length(q));
    vec3 base=mix(vec3(.218,.287,.339),vec3(.28,.355,.399),fade);
    base=mix(base,base*1.24,line*fade*.55);
    if(basinHalfExtent.x>0. && basinHalfExtent.y>0.) {
        vec2 pos=abs(p.xz)/basinHalfExtent;
        float edge=max(pos.x,pos.y);
        float tile=1.-smoothstep(1.09,1.105,edge);
        float grout=1.-smoothstep(.008,.035,min(dist.x,dist.y));
        vec3 ceramic=mix(vec3(.41,.48,.48),vec3(.26,.35,.36),grout);
        ceramic*=1.-.25*(smoothstep(.99,1.00,edge)-smoothstep(1.025,1.035,edge));
        base=mix(base,ceramic,tile);
    }
    if(ball.w>0.) {
        vec2 off=p.xz-(ball.xz-(ball.y-floorY)*sun.xz/sun.y);
        float shadow=exp(-dot(off,off)/(1.5*ball.w*ball.w));
        base*=1.-.26*shadow;
    }
    return base;
}
float floorHit(vec3 o,vec3 d) {
    if(d.y>=-.0001) return 1.e6;
    float t=(floorY-o.y)/d.y;
    return t>.0005?t:1.e6;
}
vec3 environment(vec3 o,vec3 d) {
    float t=floorHit(o,d), b=sphereHit(o,d);
    if(b<min(t,1.e5))return ballColor(o+b*d,d);
    if(t<1.e5)return mix(floorColor(o+d*t),sky(d),1.-exp(-.013*t));
    return sky(d);
}
`;
const waterVertex = `#version 300 es
precision highp float;
layout(location=0) in vec3 point;
layout(location=1) in vec3 normal;
layout(location=2) in float thickness;
out vec3 wp,wn; out float wt;
${cameraShader}
void main(){wp=point;wn=normal;wt=thickness;gl_Position=projectPoint(point);}
`;
const waterFragment = `#version 300 es
precision highp float;
in vec3 wp,wn; in float wt; out vec4 color;
${cameraShader}
${sceneShader}
void main(){
    vec3 d=normalize(wp-eye), n=normalize(wn);
    if(dot(n,d)>0.) n=-n;
    vec3 bend=refract(d,n,1./1.333);
    vec3 reflection=reflect(d,n);
    float facing=max(dot(-d,n),0.);
    float fresnel=.022+.978*pow(1.-facing,5.);
    float thinWater=sceneCase==3?.48:1.;
    float distanceInWater=clamp(wt*thinWater/max(.22,dot(-d,n)),.045,2.);
    vec3 absorption=sceneCase==3?vec3(2.1,.68,.42):vec3(4.1,1.14,.68);
    vec3 trans=exp(-distanceInWater*absorption);
    vec3 through=environment(wp+bend*.002,bend)*trans+vec3(.025,.33,.40)*(1.-trans);
    vec3 reflected=environment(wp+reflection*.004,reflection);
    float glossPower=sceneCase==4?44.:(sceneCase==3?74.:105.);
    float gloss=pow(max(dot(n,normalize(sun-d)),0.),glossPower);
    float slope=clamp(1.-abs(n.y),0.,1.);
    vec3 water=mix(through,reflected,clamp(fresnel+.095,0.,1.))+
        vec3(.035,.10,.105)*slope+vec3(1.,.97,.86)*gloss*.80;
    if(sceneCase == 4) {
        float broad=sin(dot(wp.xz,vec2(.72,.38))*.91)*sin(dot(wp.xz,vec2(-.24,.87))*.64);
        float crest=smoothstep(.24,.86,wp.y);
        float foam=max(smoothstep(.24,.52,slope)*.54,crest*.48)*smoothstep(-.32,.38,broad);
        water=mix(water,vec3(.78,.90,.93),foam*.84);
        water=mix(water,vec3(.04,.28,.34),smoothstep(.17,.48,slope)*.16);
        water=mix(water,vec3(.065,.28,.36),.23);
        water+=vec3(.11,.18,.20)*gloss*.50;
        float edgeDistance=min(basinHalfExtent.x-abs(wp.x),basinHalfExtent.y-abs(wp.z));
        water=mix(water,floorColor(vec3(wp.x,-1.6,wp.z)),1.-smoothstep(0.,1.8,edgeDistance));
    } else if(sceneCase == 3) {
        water=mix(water,vec3(.08,.40,.49),.20);
        water+=vec3(.14,.21,.22)*gloss*.42;
    }
    color=vec4(water,1.);
}`;
const fixtureVertex = `#version 300 es
precision highp float;
layout(location=0) in vec3 point;
layout(location=1) in vec3 normal;
out vec3 wp,wn;
${cameraShader}
void main(){wp=point;wn=normal;gl_Position=projectPoint(point);}
`;
const fixtureFragment = `#version 300 es
precision highp float;
in vec3 wp,wn;out vec4 color;
uniform vec3 eye,materialColor;
const vec3 sun=vec3(.46,.79,-.40);
void main(){
    vec3 n=normalize(wn),d=normalize(wp-eye);
    float diffuse=.25+.72*max(dot(n,sun),0.);
    float spec=pow(max(dot(reflect(-sun,n),-d),0.),42.);
    color=vec4(materialColor*diffuse+vec3(.67,.76,.82)*spec*.7,1.);
}`;

function createFountainFixtures(gl) {
    const fixture=(vertices,indices,color)=>{
        const vao=gl.createVertexArray(),vbo=gl.createBuffer(),ibo=gl.createBuffer();
        gl.bindVertexArray(vao);gl.bindBuffer(gl.ARRAY_BUFFER,vbo);gl.bufferData(gl.ARRAY_BUFFER,vertices,gl.STATIC_DRAW);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ibo);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,indices,gl.STATIC_DRAW);
        for(const [i,n,offset] of [[0,3,0],[1,3,12]]){
            gl.enableVertexAttribArray(i);gl.vertexAttribPointer(i,n,gl.FLOAT,false,36,offset);
        }
        return {vao,count:indices.length,color};
    };
    const nozzle=()=>{
        const start=[-.47,.10,0],end=[-.4585,.17,0],axis=[end[0]-start[0],end[1]-start[1],0];
        const length=Math.hypot(...axis);axis[0]/=length;axis[1]/=length;
        const u=[axis[1],-axis[0],0],v=[0,0,1],segments=20,vertices=[],indices=[];
        for(let ring=0;ring<2;ring++)for(let i=0;i<=segments;i++){
            const angle=i/segments*Math.PI*2,c=Math.cos(angle),s=Math.sin(angle),radius=.024;
            const normal=[u[0]*c,u[1]*c,s],center=ring?end:start;
            vertices.push(center[0]+normal[0]*radius,center[1]+normal[1]*radius,center[2]+normal[2]*radius,
                normal[0],normal[1],normal[2],0,0,0);
        }
        for(let i=0;i<segments;i++){const a=i,b=segments+1+i;indices.push(a,b,a+1,a+1,b,b+1);}
        return fixture(new Float32Array(vertices),new Uint32Array(indices),[.12,.18,.22]);
    };
    return [nozzle()];
}
const stageFragment = `#version 300 es
precision highp float;
precision highp sampler3D;
out vec4 color;
${cameraShader}
${sceneShader}
uniform bool isSmoke;
uniform sampler3D volume,material;
uniform bool hasMaterial;
uniform float extinction;
uniform bool highQuality,manualMaterialFilter;
uniform ivec3 volumeDimensions;
uniform vec3 volumeCellSize, smokeLow, smokeHigh;
const vec3 low=vec3(-2.7,-.45,-2.7), span=vec3(5.4,8.4,5.4);
vec2 intersectBox(vec3 o,vec3 d) {
    vec3 inv=1./(d+vec3(1.e-7));
    vec3 a=(smokeLow-o)*inv,b=(smokeHigh-o)*inv;
    return vec2(max(max(min(a.x,b.x),min(a.y,b.y)),min(a.z,b.z)),
                min(min(max(a.x,b.x),max(a.y,b.y)),max(a.z,b.z)));
}
float hash(vec3 v) {
    vec3 q=fract(v*.1031);
    q+=dot(q,q.yzx+33.33);
    return fract((q.x+q.y)*q.z);
}
float noise3(vec3 p) {
    vec3 i=floor(p),w=fract(p);w=w*w*(3.-2.*w);
    float a=mix(hash(i),hash(i+vec3(1,0,0)),w.x);
    float b=mix(hash(i+vec3(0,1,0)),hash(i+vec3(1,1,0)),w.x);
    float c=mix(hash(i+vec3(0,0,1)),hash(i+vec3(1,0,1)),w.x);
    float e=mix(hash(i+vec3(0,1,1)),hash(i+vec3(1)),w.x);
    return mix(mix(a,b,w.y),mix(c,e,w.y),w.z);
}
vec3 sampleMaterial(vec3 uv) {
    if(!manualMaterialFilter) return texture(material,uv).xyz;
    vec3 p=uv*vec3(volumeDimensions)-.5, base=floor(p), f=fract(p);
    ivec3 lo=ivec3(base), hi=lo+ivec3(1), last=volumeDimensions-ivec3(1);
    vec3 c000=texelFetch(material,clamp(ivec3(lo.x,lo.y,lo.z),ivec3(0),last),0).xyz;
    vec3 c100=texelFetch(material,clamp(ivec3(hi.x,lo.y,lo.z),ivec3(0),last),0).xyz;
    vec3 c010=texelFetch(material,clamp(ivec3(lo.x,hi.y,lo.z),ivec3(0),last),0).xyz;
    vec3 c110=texelFetch(material,clamp(ivec3(hi.x,hi.y,lo.z),ivec3(0),last),0).xyz;
    vec3 c001=texelFetch(material,clamp(ivec3(lo.x,lo.y,hi.z),ivec3(0),last),0).xyz;
    vec3 c101=texelFetch(material,clamp(ivec3(hi.x,lo.y,hi.z),ivec3(0),last),0).xyz;
    vec3 c011=texelFetch(material,clamp(ivec3(lo.x,hi.y,hi.z),ivec3(0),last),0).xyz;
    vec3 c111=texelFetch(material,clamp(ivec3(hi.x,hi.y,hi.z),ivec3(0),last),0).xyz;
    return mix(mix(mix(c000,c100,f.x),mix(c010,c110,f.x),f.y),
               mix(mix(c001,c101,f.x),mix(c011,c111,f.x),f.y),f.z);
}
float smokeShadow(vec3 p) {
    float rayLength=intersectBox(p,sun).y;
    float depth=0.;
    int sampleCount=highQuality?16:7;
    for(int k=0;k<16;k++){
        if(k>=sampleCount)break;
        float a=float(k)/float(sampleCount), b=float(k+1)/float(sampleCount);
        float s=.5*(a*a+b*b)*rayLength;
        depth+=texture(volume,(p+sun*s-low)/span).r*(b*b-a*a)*rayLength*extinction;
    }
    return .12+.69*exp(-.85*depth)+.19*exp(-.17*depth);
}
void main(){
    vec3 d=cameraRay(gl_FragCoord.xy);
    float floorT=floorHit(eye,d), tb=sphereHit(eye,d);
    float opaque=min(tb,floorT);
    vec3 rgb=environment(eye,d);
    if(opaque<1.e5){
        vec4 clip=projectPoint(eye+d*opaque);gl_FragDepth=clamp(clip.z/clip.w*.5+.5,0.,1.);
    } else {gl_FragDepth=1.;}
    if(isSmoke){
        if(floorT<1.e5){
            vec3 floorPoint=eye+d*floorT;
            vec2 sh=intersectBox(floorPoint,sun);
            if(sh.y>max(0.,sh.x)) rgb*=mix(.64,1.,smokeShadow(floorPoint+sun*max(0.,sh.x)));
        }
        vec2 interval=intersectBox(eye,d);
        float start=max(0.,interval.x), end=min(interval.y,opaque);
        if(end>start){
            float cell=min(volumeCellSize.x,min(volumeCellSize.y,volumeCellSize.z));
            float targetStep=cell*(highQuality?.62:1.0);
            float sampleCount=clamp(ceil((end-start)/targetStep),1.,highQuality?208.:96.);
            float stepSize=(end-start)/sampleCount, trans=1.;
            vec3 lum=vec3(0.);
            // Use fixed screen jitter. The density and its material displacement are native fields.
            float jitter=.4+.2*fract(52.9829189*fract(dot(gl_FragCoord.xy,vec2(.06711056,.00583715))));
            for(int i=0;i<208;i++) {
                if(float(i)>=sampleCount)break;
                vec3 p=eye+d*(start+(float(i)+jitter)*stepSize);
                vec3 uv=(p-low)/span;
                vec2 field=texture(volume,uv).rg;
                if(field.x<.001) continue;
                float rho=field.x, detail=.5;
                if(hasMaterial){
                    vec3 q=(p+sampleMaterial(uv).xyz)*3.15;
                    q+=.72*vec3(noise3(q*.6)-.5,noise3(q.yzx*.64+7.)-.5,noise3(q.zxy*.68+11.)-.5);
                    detail=smoothstep(.23,.77,.65*noise3(q)+.24*noise3(q.yzx*2.13+3.)+.11*noise3(q.zxy*4.49+11.));
                    // Both detail bands use the advected coordinates. Fade the finer band
                    // as the optical depth increases so it resolves the rim without mottling the core.
                    if (highQuality) {
                        float wisps=noise3(q.zxy*5.1+vec3(5.7,2.3,11.2))-.5;
                        float edge=(1.-smoothstep(.12,.36,rho))*smoothstep(.005,.035,rho);
                        detail=clamp(detail+wisps*.32*edge,0.,1.);
                    }
                    float broken=max(0.,rho*(.55+1.42*detail)-.065*(1.-detail)*(1.-detail));
                    rho=mix(rho*smoothstep(.002,.022,rho),broken,smoothstep(.006,.043,rho));
                }
                float heat=smoothstep(495.,1450.,293.15+1600.*field.y*(.87+.13*detail));
                float a=1.-exp(-rho*extinction*(1.-.36*heat)*stepSize);
                float lit=smokeShadow(p);
                float facing=(field.x-texture(volume,uv+sun*.095/span).r)/(.035+2.*field.x);
                float light=(.25+1.22*lit)*clamp(1.+1.05*facing,.68,1.30);
                vec3 soot=mix(vec3(.55,.58,.61),vec3(.64,.34,.14),heat*.43);
                vec3 fire=vec3(1.,.075+.34*heat,.012+.052*heat*heat)*pow(heat,2.7)*3.1;
                lum+=trans*a*(soot*light+fire);trans*=1.-a;
                if(trans<.012)break;
            }
            // Retain contrast in sunlit folds instead of clipping the whole bright face.
            lum=min(lum,vec3(.72))+vec3(.28)*(1.-exp(-max(lum-.72,vec3(0.))/.28));
            rgb=rgb*trans+lum;
        }
    }
    color=vec4(rgb,1.);
}`;

function program(gl, vert, frag) {
    const result=gl.createProgram();
    for (const [type,src] of [[gl.VERTEX_SHADER,vert],[gl.FRAGMENT_SHADER,frag]]) {
        const stage=gl.createShader(type);
        gl.shaderSource(stage,src);gl.compileShader(stage);
        if (!gl.getShaderParameter(stage,gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(stage));
        gl.attachShader(result,stage);gl.deleteShader(stage);
    }
    gl.linkProgram(result);
    if (!gl.getProgramParameter(result,gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(result));
    return result;
}
function normalize(v){const l=Math.hypot(...v);return v.map(x=>x/l);}
function cross(a,b){return [a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]];}

export class FluidRenderer {
    constructor(canvas) {
        this.canvas=canvas;
        const gl=canvas.getContext('webgl2',{antialias:true,alpha:false,powerPreference:'high-performance'});
        if(!gl)throw new Error('当前浏览器无法创建 WebGL 2 画面。');
        this.gl=gl;
        this.stage=program(gl,fullscreenVertex,stageFragment);
        this.water=program(gl,waterVertex,waterFragment);
        this.fixture=program(gl,fixtureVertex,fixtureFragment);
        this.uniforms=new Map();
        for(const p of [this.stage,this.water,this.fixture]){
            const u={};
            for(const name of ['eye','forward','up','side','viewport','focal','floorY','cellSize','basinHalfExtent','sceneCase','ball','isSmoke','volume','material','hasMaterial','extinction','materialColor','highQuality','manualMaterialFilter','volumeDimensions','volumeCellSize','smokeLow','smokeHigh'])
                u[name]=gl.getUniformLocation(p,name);
            this.uniforms.set(p,u);
        }
        this.empty=gl.createVertexArray();this.mesh=gl.createVertexArray();
        gl.bindVertexArray(this.mesh);
        this.vertices=gl.createBuffer();this.indices=gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER,this.vertices);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,this.indices);
        for(const [i,n,offset] of [[0,3,0],[1,3,12],[2,1,32]]){
            gl.enableVertexAttribArray(i);gl.vertexAttribPointer(i,n,gl.FLOAT,false,36,offset);
        }
        this.volume=gl.createTexture();this.material=gl.createTexture();
        this.fountainFixtures=createFountainFixtures(gl);
        this.floatLinear=!!gl.getExtension('OES_texture_float_linear');
        this.configureTexture(this.volume,0,gl.LINEAR);
        gl.texImage3D(gl.TEXTURE_3D,0,gl.RG8,1,1,1,0,gl.RG,gl.UNSIGNED_BYTE,new Uint8Array(2));
        this.configureTexture(this.material,1,this.floatLinear?gl.LINEAR:gl.NEAREST);
        gl.texImage3D(gl.TEXTURE_3D,0,gl.RGB32F,1,1,1,0,gl.RGB,gl.FLOAT,new Float32Array(3));
        this.volumeSize='';this.setCase(0);
    }
    configureTexture(tex,index,filter){
        const gl=this.gl;
        gl.activeTexture(gl.TEXTURE0+index);gl.bindTexture(gl.TEXTURE_3D,tex);
        gl.texParameteri(gl.TEXTURE_3D,gl.TEXTURE_MIN_FILTER,filter);gl.texParameteri(gl.TEXTURE_3D,gl.TEXTURE_MAG_FILTER,filter);
        for(const axis of [gl.TEXTURE_WRAP_S,gl.TEXTURE_WRAP_T,gl.TEXTURE_WRAP_R])gl.texParameteri(gl.TEXTURE_3D,axis,gl.CLAMP_TO_EDGE);
        gl.pixelStorei(gl.UNPACK_ALIGNMENT,1);
    }
    setCase(kind){this.kind=kind;this.isSmoke=!!samples[kind].volume;this.count=0;this.ball=[0,0,0,0];this.hasMaterial=false;this.hasFrame=false;this.resetCamera();}
    resetCamera(){
        const smoke=this.isSmoke;
        this.yaw=smoke?-.23:.66;this.pitch=smoke?.105:.44;
        if(smoke){
            const camera=samples[this.kind].camera;
            this.pitch=camera?.pitch ?? .105;
            this.distance=camera?.distance ?? 7.75;
            this.target=[.02,camera?.targetY ?? 2.54,-.03];
            return;
        }
        if(this.kind===2){this.pitch=.44;this.distance=1.86;this.target=[0,.075,0];return;}
        if(this.kind===3){this.yaw=.08;this.pitch=.35;this.distance=3.2;this.target=[.02,.78,0];return;}
        if(this.kind===4){this.pitch=.27;this.distance=9.5;this.target=[0,.25,0];return;}
        if(this.kind===5){this.pitch=.32;this.distance=3.05;this.target=[0,.32,0];return;}
        this.pitch=.44;this.distance=1.64;this.target=[0,.105,0];
    }
    rotate(dx,dy){this.yaw+=dx;this.pitch=Math.min(1.38,Math.max(.045,this.pitch+dy));}
    zoom(factor){
        const smoke=this.isSmoke;
        const ocean=this.kind===4;
        this.distance=Math.min(smoke?16:(ocean?32:6),Math.max(smoke?4.3:(ocean?4:1.15),this.distance*factor));
    }
    update(frame){
        const gl=this.gl;
        this.hasFrame=true;
        this.highQuality=frame.highQuality!==false;
        this.ball=this.kind===2?frame.stats.slice(0,4):[0,0,0,0];
        if(this.isSmoke){
            // Keep one texel outside the occupied cells for trilinear filtering.
            // This bounds only ray marching; the native simulation retains its full domain.
            const low=[-2.7,-.45,-2.7], span=[5.4,8.4,5.4];
            const bounds=frame.highQuality!==false && frame.smokeBounds;
            this.smokeLow=low.map((origin,i)=>bounds ? origin+span[i]*Math.max(0,bounds[i]-1)/frame.dimensions[i] : origin);
            this.smokeHigh=low.map((origin,i)=>origin+span[i]*(bounds ? Math.min(1,(bounds[i+3]+1)/frame.dimensions[i]) : 1));
            const [w,h,d]=frame.dimensions;const key=frame.dimensions.join('/');
            this.volumeDimensions=[w,h,d];
            this.volumeCellSize=[5.4/w,8.4/h,5.4/d];
            const changed=key!==this.volumeSize;
            gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_3D,this.volume);
            if(changed)gl.texImage3D(gl.TEXTURE_3D,0,gl.RG8,w,h,d,0,gl.RG,gl.UNSIGNED_BYTE,frame.volume);
            else gl.texSubImage3D(gl.TEXTURE_3D,0,0,0,0,w,h,d,gl.RG,gl.UNSIGNED_BYTE,frame.volume);
            this.hasMaterial=!!frame.material;
            if(frame.material) {
                gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_3D,this.material);
                const origin=frame.materialOrigin ?? [0,0,0], size=frame.materialSize ?? frame.dimensions;
                if(changed)gl.texImage3D(gl.TEXTURE_3D,0,gl.RGB32F,w,h,d,0,gl.RGB,gl.FLOAT,null);
                gl.texSubImage3D(gl.TEXTURE_3D,0,...origin,...size,gl.RGB,gl.FLOAT,frame.material);
            }
            this.extinction=frame.extinction;
            this.volumeSize=key;
        }else{
            gl.bindVertexArray(this.mesh);
            gl.bindBuffer(gl.ARRAY_BUFFER,this.vertices);gl.bufferData(gl.ARRAY_BUFFER,frame.vertices,gl.DYNAMIC_DRAW);
            gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,this.indices);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,frame.indices,gl.DYNAMIC_DRAW);
            this.count=frame.indices.length;
        }
    }
    draw(){
        const gl=this.gl,canvas=this.canvas;
        if(!canvas.clientWidth||!canvas.clientHeight||gl.isContextLost())return;
        const cap=this.highQuality?(this.isSmoke?2000:2304):(this.isSmoke?880:1440);
        const ratio=Math.min(window.devicePixelRatio||1,1.8,cap/canvas.clientWidth);
        const w=Math.max(1,Math.round(canvas.clientWidth*ratio)),h=Math.max(1,Math.round(canvas.clientHeight*ratio));
        if(canvas.width!==w||canvas.height!==h){canvas.width=w;canvas.height=h;}
        gl.viewport(0,0,w,h);
        const aspect=w/h, distance=this.distance*Math.max(1,(this.isSmoke?1.08:1.68)/aspect);
        const x=Math.sin(this.yaw)*Math.cos(this.pitch),z=-Math.cos(this.yaw)*Math.cos(this.pitch);
        const forward=[-x,-Math.sin(this.pitch),-z];
        const side=normalize(cross([0,1,0],forward)),up=cross(forward,side);
        const eye=this.target.map((v,i)=>v-forward[i]*distance);
        const activate=(p)=>{
            const u=this.uniforms.get(p);gl.useProgram(p);
            gl.uniform3fv(u.eye,eye);gl.uniform3fv(u.side,side);gl.uniform3fv(u.up,up);gl.uniform3fv(u.forward,forward);
            gl.uniform2f(u.viewport,w,h);gl.uniform1f(u.focal,this.isSmoke?2.17:(this.kind===4?1.85:2.26));
            const ocean=this.kind===4;
            const extents=this.kind===0?[.60,.60]:(this.kind===2?[.74,.74]:(this.kind===3?[.78,.78]:(ocean?[12,9]:(this.kind===5?[1.30,.40]:[0,0]))));
            gl.uniform2fv(u.basinHalfExtent,extents);gl.uniform1i(u.sceneCase,this.kind);
            gl.uniform1f(u.cellSize,this.isSmoke?1.:(ocean?2.0:.15));
            gl.uniform1f(u.floorY,this.isSmoke?0.:(this.kind===4?-1.6:-.018));gl.uniform4fv(u.ball,this.ball);
            return u;
        };
        gl.clearDepth(1);gl.clear(gl.DEPTH_BUFFER_BIT);gl.enable(gl.DEPTH_TEST);gl.depthFunc(gl.LEQUAL);
        const u=activate(this.stage);
        gl.uniform3fv(u.smokeLow,this.smokeLow||[-2.7,-.45,-2.7]);
        gl.uniform3fv(u.smokeHigh,this.smokeHigh||[2.7,7.95,2.7]);gl.uniform1i(u.isSmoke,this.isSmoke&&this.hasFrame);
        gl.uniform1f(u.extinction,this.extinction ?? 22);gl.uniform1i(u.volume,0);gl.uniform1i(u.material,1);gl.uniform1i(u.hasMaterial,this.hasMaterial);
        gl.uniform1i(u.highQuality,this.highQuality!==false);
        gl.uniform1i(u.manualMaterialFilter,this.highQuality!==false&&!this.floatLinear);
        gl.uniform3iv(u.volumeDimensions,this.volumeDimensions||[1,1,1]);
        gl.uniform3fv(u.volumeCellSize,this.volumeCellSize||[1,1,1]);
        gl.bindVertexArray(this.empty);gl.drawArrays(gl.TRIANGLES,0,3);
        if(!this.isSmoke&&this.count){
            activate(this.water);gl.bindVertexArray(this.mesh);gl.drawElements(gl.TRIANGLES,this.count,gl.UNSIGNED_INT,0);
        }
        if(this.kind===3){
            const u=activate(this.fixture);
            for(const fixture of this.fountainFixtures){
                gl.uniform3fv(u.materialColor,fixture.color);
                gl.bindVertexArray(fixture.vao);
                gl.drawElements(gl.TRIANGLES,fixture.count,gl.UNSIGNED_INT,0);
            }
        }
    }
}
