// Exercise the same WebAssembly module and memory layouts used by the gallery Worker.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { packSmokeMaterial } from './volume.js';
import { initialCase } from './cases.js';

for (const [query, expected] of [['',0], ['?case=unknown',0], ['?case=trail-burst',6], ['?case=cluster-bloom',7]]) {
  assert.equal(initialCase(query),expected);
}

const directory = path.resolve(process.argv[2] ?? '.');
const { default: createFluid } = await import(pathToFileURL(path.join(directory, 'fluid-native.mjs')));
const m = await createFluid({ wasmBinary: await readFile(path.join(directory, 'fluid-native.wasm')) });
const status = value => assert.equal(value, 1, m.UTF8ToString(m._fluid_error()));
const advance = count => { for (let i=0; i<count; i++) status(m._fluid_step()); };
const getStats = () => new Float32Array(m.HEAPF32.buffer, m._fluid_stats(), 8).slice();
function mesh(openSurface = false) {
  const count = m._fluid_vertex_count(), indices = m._fluid_index_count();
  assert.ok(count > 16 && indices > 24 && indices % 3 === 0);
  const data = new Float32Array(m.HEAPF32.buffer, m._fluid_vertices(), 9*count);
  const faces = new Uint32Array(m.HEAPU32.buffer, m._fluid_indices(), indices);
  const edges = new Map();
  let maxY = -Infinity;
  for (let v=0; v<count; ++v) {
    const i=v*9, normal=Math.hypot(data[i+3], data[i+4], data[i+5]);
    assert.ok(normal > 0.98 && normal < 1.02 && (openSurface || data[i+8] > 0));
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
  if (openSurface) {
    const counts = Array.from(edges.values());
    assert.ok(counts.includes(1), 'ocean patch has an open boundary');
    assert.ok(counts.every(n => n === 1 || n === 2), 'manifold ocean surface');
  } else {
    for (const n of edges.values()) assert.equal(n, 2, 'closed surface');
  }
  return maxY;
}
// The same case must allocate a finer physical representation at the high tier.
const volumeKinds = [1, 6, 7];
for (const kind of [0, 1, 2, 3, 4, 5, 6, 7]) {
  status(m._fluid_reset_quality(kind, 0));
  const standardParticles = m._fluid_particle_count();
  const standardIndices = m._fluid_index_count();
  if (volumeKinds.includes(kind)) {
    assert.deepEqual([m._fluid_nx(),m._fluid_ny(),m._fluid_nz()], [45,70,45]);
  }
  status(m._fluid_reset(kind));
  if (volumeKinds.includes(kind)) {
    assert.deepEqual([m._fluid_nx(),m._fluid_ny(),m._fluid_nz()], [90,140,90]);
  } else {
    assert.ok(m._fluid_index_count() > 1.3 * standardIndices);
  }
  if (standardParticles > 0) assert.ok(m._fluid_particle_count() > 1.3 * standardParticles);
}
status(m._fluid_reset(0));
status(m._fluid_advance(3));
const batchedWater = vertices().slice();
status(m._fluid_reset(0));
advance(3);
assert.deepEqual(vertices(), batchedWater, 'batching snapshots must preserve fixed-tick dynamics');
status(m._fluid_reset(0));
assert.equal(m._fluid_time(),0);
const dropTop = mesh();
advance(4);
assert.ok(mesh() < dropTop - 0.08,'drop must hit the pool');
assert.equal(m._fluid_push(),0);
status(m._fluid_reset(1));
assert.ok(m._fluid_extinction()>0);
const nx=m._fluid_nx(),ny=m._fluid_ny(),nz=m._fluid_nz();
assert.ok(nx >= 63 && ny >= 98 && nz === nx, "default smoke must use the high-resolution field");
function smokeSnapshot() {
  const view = new Uint8Array(m.HEAPU8.buffer,m._fluid_volume(),2*nx*ny*nz);
  let weighted=0,total=0,heat=0,peakHeat=0;
  const bounds=[nx,ny,nz,0,0,0];
  for (let z=0;z<nz;z++) for (let y=0;y<ny;y++) for(let x=0;x<nx;x++) {
    const i=2*(x+nx*(y+ny*z)); weighted+=y*view[i]; total+=view[i];
    heat+=view[i]*view[i+1];
    peakHeat=Math.max(peakHeat,view[i+1]);
    if (view[i]) {
      bounds[0]=Math.min(bounds[0],x); bounds[3]=Math.max(bounds[3],x+1);
      bounds[1]=Math.min(bounds[1],y); bounds[4]=Math.max(bounds[4],y+1);
      bounds[2]=Math.min(bounds[2],z); bounds[5]=Math.max(bounds[5],z+1);
    }
  }
  const pointer=m._fluid_smoke_bounds()/4;
  assert.deepEqual(Array.from(m.HEAPU32.subarray(pointer,pointer+6)),bounds,
    'the rendering bounds must include every nonempty density cell');
  const material = m._fluid_material()/4;
  const full = m.HEAPF32.subarray(material, material + nx*ny*nz*3);
  const tile = packSmokeMaterial(full, [nx,ny,nz], bounds);
  const [ox,oy,oz] = tile.materialOrigin, [w,h,d] = tile.materialSize;
  assert.ok(tile.material.byteLength < full.byteLength);
  for (const [origin, size, first, end, extent] of [
    [ox,w,bounds[0],bounds[3],nx], [oy,h,bounds[1],bounds[4],ny], [oz,d,bounds[2],bounds[5],nz]
  ]) {
    assert.equal(origin, Math.max(0,first-1));
    assert.equal(origin+size, Math.min(extent,end+1));
  }
  for (let z=0; z<d; ++z) for (let y=0; y<h; ++y) {
    const src = 3*(ox+nx*(oy+y+ny*(oz+z))), dst = 3*w*(y+h*z);
    assert.deepEqual(tile.material.subarray(dst,dst+3*w), full.subarray(src,src+3*w));
  }
  assert.ok(total>0);
  return {height: weighted/total, total, peakHeat, meanHeat: heat/total};
}
const start=smokeSnapshot();
assert.ok(start.peakHeat > 12);
advance(30);
assert.ok(smokeSnapshot().height > start.height + 1,'native smoke must rise');
assert.ok(m._fluid_material()>0);
// Count separate smoke tracks crossing a shell around the authored source, and
// warm regions at different azimuths. Sample the same RG8 field the viewer shades.
function plumePattern() {
  const field = m.HEAPU8.subarray(m._fluid_volume(), m._fluid_volume()+2*nx*ny*nz);
  const shell = new Uint32Array(36), hotDirections = new Uint32Array(8);
  let hotCoreCells = 0;
  for (let z=0; z<nz; ++z) for (let x=0; x<nx; ++x) {
    const dx = -2.7+(x+0.5)*5.4/nx-0.02, dz = -2.7+(z+0.5)*5.4/nz+0.03;
    const radius = Math.hypot(dx,dz);
    const angle = (Math.atan2(dz,dx)/(2*Math.PI)+1)%1;
    for (let y=0; y<ny; ++y) {
      const i=2*(x+nx*(y+ny*z));
      if (field[i]<8) continue;
      if (radius>=1.3 && radius<=1.62) ++shell[Math.floor(angle*shell.length)];
      if (field[i+1]<=90) continue;
      if (radius>0.34) ++hotDirections[Math.floor(angle*hotDirections.length)];
      const height = -0.45+(y+0.5)*8.4/ny;
      if (radius<0.45 && Math.abs(height-0.52)<0.5) ++hotCoreCells;
    }
  }
  const active = Array.from(shell, count => count>=6);
  const arms = active.filter((on,i) => on && !active[(i+active.length-1)%active.length]).length;
  return {arms, hotCoreCells, hotDirections: hotDirections.filter(count => count>12).length};
}
for (const kind of [6, 7]) {
  status(m._fluid_reset(kind));
  advance(6);
  const launch = plumePattern();
  advance(18);
  const early = smokeSnapshot(), prelude = plumePattern();
  advance(24);
  const bloom = smokeSnapshot();
  assert.ok(bloom.total > early.total, 'the later bloom must add optical density');
  if (kind === 6) {
    assert.ok(launch.arms===0 && prelude.arms>=4, 'separate outgoing smoke trails must reach the outer shell');
    assert.ok(bloom.meanHeat > 2*early.meanHeat && plumePattern().hotCoreCells > prelude.hotCoreCells+16,
      'the central volume must brighten after the trails emerge');
  } else {
    assert.ok(prelude.hotDirections >= launch.hotDirections+2, 'successive off-center pockets must light up in new directions');
    assert.ok(bloom.height > early.height+1 && bloom.meanHeat > 20, 'heated clustered puffs must rise');
  }
}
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
// Measure the native output meshes rather than the screen-space shader.
status(m._fluid_reset(3));
const poolTop = mesh();
advance(27);
assert.ok(mesh() > poolTop + 1.0, 'the fountain must rise above its nozzle');
advance(66);
assert.ok(mesh() > poolTop + 1.0, 'the jet must continue after the first parcels fall');
assert.equal(m._fluid_push(), 0);

function vertices() {
  return new Float32Array(m.HEAPF32.buffer, m._fluid_vertices(), 9*m._fluid_vertex_count());
}
status(m._fluid_reset(4));
assert.ok(mesh(true) > 0.3, 'ocean swells have nonzero height');
const initialOcean = vertices().slice();
advance(12);
const oceanNow = vertices();
let heightChange = 0, normalChange = 0;
for (let i = 0; i < initialOcean.length; i += 9) {
  heightChange += Math.abs(initialOcean[i+1] - oceanNow[i+1]);
  normalChange += Math.abs(initialOcean[i+3] - oceanNow[i+3]);
}
assert.ok(heightChange/m._fluid_vertex_count() > 0.08, 'waves must propagate across the patch');
assert.ok(normalChange/m._fluid_vertex_count() > 0.02, 'wave normals must follow the changing geometry');
status(m._fluid_reset(4));
assert.deepEqual(vertices(), initialOcean, 'restart must restore the original wave phase');

function frontX() {
  const data = vertices(), x = [];
  for (let i = 0; i < data.length; i += 9) x.push(data[i]);
  x.sort((a,b) => a-b);
  return x[Math.floor(x.length * 0.9)];
}
status(m._fluid_reset(5));
const damTop = mesh(), damFront = frontX();
advance(24);
assert.ok(mesh() < damTop * 0.85, 'the dam-break column must collapse');
assert.ok(frontX() > damFront + 0.7, 'the water front must move down the dry channel');
assert.equal(m._fluid_reset(8),0);
assert.ok(m.UTF8ToString(m._fluid_error()).length>0);
console.log('Eight WebAssembly fluid reference cases passed.');
