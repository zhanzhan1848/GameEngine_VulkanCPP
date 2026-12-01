import {samples} from './cases.js';
import {packSmokeMaterial} from './volume.js';
import createFluidModule from './fluid-native.mjs';

const moduleReady = createFluidModule();
let kind = 0, highQuality = true;

function readSnapshot(m, generation) {
  const stats = m.HEAPF32.slice(m._fluid_stats() / 4, m._fluid_stats() / 4 + 8);
  const frame = {type: 'frame', generation, kind, highQuality, particles: m._fluid_particle_count(), time: m._fluid_time(), stats};
  const buffers = [stats.buffer];
  if (samples[kind].volume) {
    frame.extinction = m._fluid_extinction();
    const bounds = m._fluid_smoke_bounds() / 4;
    frame.smokeBounds = m.HEAPU32.slice(bounds, bounds + 6);
    frame.dimensions = [m._fluid_nx(), m._fluid_ny(), m._fluid_nz()];
    const cells = frame.dimensions.reduce((a,b) => a*b, 1);
    const volume = m._fluid_volume();
    frame.volume = m.HEAPU8.slice(volume, volume + cells*2);
    buffers.push(frame.volume.buffer);
    const material = m._fluid_material() / 4;
    if (material) {
      const full = m.HEAPF32.subarray(material, material + cells*3);
      if (highQuality) Object.assign(frame, packSmokeMaterial(full, frame.dimensions, frame.smokeBounds));
      else frame.material = full.slice();
      buffers.push(frame.material.buffer);
    }
  } else {
    const vertex = m._fluid_vertices() / 4, index = m._fluid_indices() / 4;
    frame.vertices = m.HEAPF32.slice(vertex, vertex + m._fluid_vertex_count()*9);
    frame.indices = m.HEAPU32.slice(index, index + m._fluid_index_count());
    buffers.push(frame.vertices.buffer, frame.indices.buffer);
  }
  self.postMessage(frame, buffers);
}

self.onmessage = async ({data}) => {
  try {
    const m = await moduleReady;
    let ok = true;
    if (data.type === 'reset') {
      kind = data.kind;
      highQuality = data.highQuality !== false;
      ok = m._fluid_reset_quality(kind, highQuality ? 1 : 0);
    } else if (data.type === 'push') {
      ok = m._fluid_push();
    } else if (data.type === 'advance') {
      ok = m._fluid_advance(data.steps);
    } else {
      throw new Error('未知的模拟操作');
    }
    if (!ok) throw new Error(m.UTF8ToString(m._fluid_error()) || '原生模拟未能推进');
    readSnapshot(m, data.generation);
  } catch (error) {
    self.postMessage({type: 'error', generation: data.generation, message: String(error.message || error)});
  }
};
