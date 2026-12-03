fn surface_record(id:u32)->u32 {
    let n=arrayLength(&material_data);
    if (n<4u || material_data[n-4u]!=0x534d4154u || material_data[n-3u]!=1u || id>=material_data[n-2u]) {return 0u;}
    let r=material_data[n-1u]+12u*id;
    if (r+12u>n-4u || (material_data[r]&1u)==0u) {return 0u;} return r;
}
fn surface_texel(offset:u32, pixel:vec2<i32>, size:vec2<i32>)->vec4<f32> {
    let p=(pixel%size+size)%size;
    let c=unpack4x8unorm(material_data[offset+u32(p.y*size.x+p.x)]);
    let rgb=select(c.rgb/12.92,pow((c.rgb+.055)/1.055,vec3<f32>(2.4)),c.rgb>vec3<f32>(.04045));
    return vec4<f32>(rgb,c.a);
}
fn surface_texture(field:u32, uv:vec2<f32>)->vec4<f32> {
    let offset=material_data[field];
    let size=vec2<i32>(i32(material_data[field+1u]),i32(material_data[field+2u]));
    if(any(size==vec2<i32>(0))) {return vec4<f32>(1.0);}
    let pixel=fract(uv)*vec2<f32>(size)-.5;
    let p=vec2<i32>(floor(pixel)); let w=fract(pixel);
    return mix(mix(surface_texel(offset,p,size),surface_texel(offset,p+vec2<i32>(1,0),size),w.x),
               mix(surface_texel(offset,p+vec2<i32>(0,1),size),surface_texel(offset,p+vec2<i32>(1,1),size),w.x),w.y);
}
fn surface_covered(r:u32, uv:vec2<f32>)->bool {
    if (r==0u || (material_data[r]&2u)==0u) {return true;}
    return bitcast<f32>(material_data[r+4u])*surface_texture(r+9u,uv).a>=bitcast<f32>(material_data[r+5u]);
}
fn surface_emission(r:u32,uv:vec2<f32>,front:bool)->vec3<f32> {
    if(r==0u || (!front && (material_data[r]&4u)==0u)) {return vec3<f32>(0.0);}
    return vec3<f32>(bitcast<f32>(material_data[r+1u]),bitcast<f32>(material_data[r+2u]),bitcast<f32>(material_data[r+3u]))*surface_texture(r+6u,uv).rgb;
}
