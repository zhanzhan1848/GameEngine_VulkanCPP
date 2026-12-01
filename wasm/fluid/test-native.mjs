// Exercise the same WebAssembly module and memory layouts used by the gallery Worker.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const directory = path.resolve(process.argv[2] ?? '.');
const { default: createFluid } = await import(pathToFileURL(path.join(directory, 'fluid-native.mjs')));
const m = await createFluid({ wasmBinary: await readFile(path.join(directory, 'fluid-native.wasm')) });
const status = value => assert.equal(value, 1, m.UTF8ToString(m._fluid_error()));
const advance = count => { for (let i=0; i<count; i++) status(m._fluid_step()); };
const getStats = () => new Float32Array(m.HEAPF32.buffer, m._fluid_stats(), 8).slice();
function mesh() {
  const count = m._fluid_vertex_count(), indices = m._fluid_index_count();
  assert.ok(count > 16 && indices > 24 && indices % 3 === 0);
  const data = new Float32Array(m.HEAPF32.buffer, m._fluid_vertices(), 9*count);
  const faces = new Uint32Array(m.HEAPU32.buffer, m._fluid_indices(), indices);
  const edges = new Map();
  let maxY = -Infinity;
  for (let v=0; v<count; ++v) {
    const i=v*9, normal=Math.hypot(data[i+3], data[i+4], data[i+5]);
    assert.ok(normal > 0.98 && normal < 1.02 && data[i+8] > 0);
    maxY=Math.max(maxY,data[i+1]);
  }
  for (let t=0; t<indices; t+=3) {
    for (let j=0; j<3; ++j) {
      const a=faces[t+j], b=faces[t+(j+1)%3];
      assert.ok(a<count && b<count && a!==b);
      const key=Math.min(a,b)*count+Math.max(a,b);
      edges.set(key,1+(edges.get(key)??0));
    }
  }
  for (const n of edges.values()) assert.equal(n,2,'closed surface');
  return maxY;
}
status(m._fluid_reset(0));
assert.equal(m._fluid_time(),0);
const dropTop = mesh();
advance(4);
assert.ok(mesh() < dropTop - 0.08,'drop must hit the pool');
assert.equal(m._fluid_push(),0);
status(m._fluid_reset(1));
assert.ok(m._fluid_extinction()>0);
const nx=m._fluid_nx(),ny=m._fluid_ny(),nz=m._fluid_nz();
assert.equal(nx,45); assert.equal(ny,70); assert.equal(nz,45);
function smokeHeight() {
  const view = new Uint8Array(m.HEAPU8.buffer,m._fluid_volume(),2*nx*ny*nz);
  let weighted=0,total=0,peakHeat=0;
  for (let z=0;z<nz;z++) for (let y=0;y<ny;y++) for(let x=0;x<nx;x++) {
    const i=2*(x+nx*(y+ny*z)); weighted+=y*view[i]; total+=view[i];
    peakHeat=Math.max(peakHeat,view[i+1]);
  }
  assert.ok(total>0 && peakHeat>12);
  return weighted/total;
}
const startY=smokeHeight();
advance(30);
assert.ok(smokeHeight()>startY+1,'native smoke must rise');
assert.ok(m._fluid_material()>0);
status(m._fluid_reset(2));
mesh();
const initialBallY=getStats()[1];
let forceDetected=false;
for(let i=0; i<45; ++i) {
  advance(1);
  const stats=getStats();
  assert.ok(stats.every(Number.isFinite));
  if (Math.abs(stats[4])>0.05) {
    forceDetected=true;
    assert.ok(Math.abs(stats[4]+stats[5])<0.001,'equal and opposite vertical force');
  }
}
assert.ok(forceDetected,'sphere must contact the water');
assert.notEqual(getStats()[1],initialBallY);
function waterSurfaceSamples() {
  const bins = new Float32Array(16*16).fill(-Infinity);
  const vertices = new Float32Array(m.HEAPF32.buffer,m._fluid_vertices(),9*m._fluid_vertex_count());
  for (let i=0; i<vertices.length; i+=9) {
    const x=vertices[i], z=vertices[i+2];
    const radius=Math.hypot(x,z);
    if (radius<0.18 || radius>0.53 || vertices[i+4]<0.3) continue;
    const index=Math.floor((x+0.64)/0.08) + 16*Math.floor((z+0.64)/0.08);
    bins[index]=Math.max(bins[index],vertices[i+1]);
  }
  return bins;
}
advance(8);
const undisturbed=waterSurfaceSamples();
status(m._fluid_reset(2));
advance(45);
status(m._fluid_push());
advance(8);
const disturbed=waterSurfaceSamples();
const deltas=Array.from(disturbed,(v,i)=>Math.abs(v-undisturbed[i])).filter(Number.isFinite);
assert.ok(deltas.length>30 && Math.max(...deltas)>0.002,
  'pushing the body must measurably move the surrounding water surface vs the same undisturbed simulation');
for (let i=53;i<150;++i) {
  advance(1);
  if (i>=135) assert.ok(m._fluid_floor_clearance()>0.005,
    'the sphere must float with real clearance from the solver floor during the final half-second');
}
assert.ok(Math.abs(m._fluid_time()-5)<1e-8);
const floating=getStats();
assert.ok(floating[1]>floating[3]+0.022 && floating[1]-floating[3]<floating[6],
  'sphere must still displace water and sit above the basin floor after five seconds');
mesh();
status(m._fluid_reset(2));
assert.equal(getStats()[1],initialBallY);
assert.equal(m._fluid_time(),0);
assert.equal(m._fluid_reset(3),0);
assert.ok(m.UTF8ToString(m._fluid_error()).length>0);
console.log('Three WebAssembly fluid reference cases passed.');
