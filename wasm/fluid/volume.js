// The shader samples material coordinates only where the linearly filtered
// density is nonzero. Its eight interpolation corners can be at most one
// voxel beyond the occupied density bounds on each axis.
export function packSmokeMaterial(full, dimensions, bounds) {
    const origin = dimensions.map((_, i) => Math.max(0, bounds[i] - 1));
    const size = dimensions.map((n, i) => Math.min(n, bounds[i + 3] + 1) - origin[i]);
    const [width, height, depth] = size;
    const row = width * 3;
    const packed = new Float32Array(row * height * depth);
    let dst = 0;
    for (let z = 0; z < depth; ++z) {
        for (let y = 0; y < height; ++y) {
            const src = 3 * (origin[0] + dimensions[0] *
                (origin[1] + y + dimensions[1] * (origin[2] + z)));
            packed.set(full.subarray(src, src + row), dst);
            dst += row;
        }
    }
    return {material: packed, materialOrigin: origin, materialSize: size};
}
