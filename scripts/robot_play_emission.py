"""Bake the Meshy Play robot's recessed lamps into its original glTF UVs."""

from math import ceil, floor
from pathlib import Path
import struct

from robot_play_poses import read_glb


def _lamp(x, y, z):
    # Bind-space distances in metres on the 1.8 m robot, facing +Z. The eye
    # sockets cross several UV islands. Author both eyes with one mirrored
    # curve so the lamps stay attached to the visor when the head turns.
    x = abs(x)
    if y > 1.6 and z > .06:
        t = x - .019
        centre = 1.666 + t * (.26 + 7 * t)
        half_height = min(.00265, .001 + t * .45, (.032 - t) * .21)
        edge = max(-t, t - .032, abs(y - centre) - half_height)
    elif z > .112:
        # The upper corners of the chest slot flare out slightly.
        dy = y - 1.3934
        edge = max(x - (.033 + .6 * dy), abs(dy) - .0028)
    else:
        return 0
    # A short soft transition at the rim and very little spill onto armor.
    if edge >= .0025:
        return 0
    if edge <= -.001:
        return 255
    if edge > .0005:
        return round(22 * ((.0025 - edge) / .002) ** 2)
    t = (edge + .001) / .0015
    return round(255 - 233 * t * t * (3 - 2 * t))


def robot_emission_mask(path: Path, width: int, height: int) -> bytearray:
    """Return one linear byte per texel, top row first, before the Play V flip."""
    doc, binary = read_glb(path)
    primitive, = doc["meshes"][0]["primitives"]

    def read(index, kind, fmt, component=5126):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        stride = struct.calcsize(fmt)
        if (acc["type"] != kind or acc["componentType"] != component or "sparse" in acc
                or view["buffer"] != 0 or view.get("byteStride", stride) != stride):
            raise ValueError("Expected tightly packed Meshy robot accessors")
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return memoryview(binary)[start:start + acc["count"] * stride]

    attrs = primitive["attributes"]
    positions = list(struct.iter_unpack("<3f", read(attrs["POSITION"], "VEC3", "<3f")))
    uvs = [(u * width - .5, v * height - .5) for u, v in
           struct.iter_unpack("<2f", read(attrs["TEXCOORD_0"], "VEC2", "<2f"))]
    indices = read(primitive["indices"], "SCALAR", "<I", 5125)
    mask = bytearray(width * height)
    covered = set()
    for a, b, c in struct.iter_unpack("<3I", indices):
        (x, y, z), (xb, yb, zb), (xc, yc, zc) = positions[a], positions[b], positions[c]
        if max(z, zb, zc) < .06 or min(x, xb, xc) > .056 or max(x, xb, xc) < -.056:
            continue
        low, high = min(y, yb, yc), max(y, yb, yc)
        if high < 1.388 or low > 1.688 or (low > 1.399 and high < 1.66):
            continue
        (u, v), (ub, vb), (uc, vc) = uvs[a], uvs[b], uvs[c]
        det = (ub - u) * (vc - v) - (uc - u) * (vb - v)
        if abs(det) < 1e-8:
            continue
        # Evaluate the lamp at each covered texel's interpolated position.
        # Sampling just the vertices loses narrow slots on large triangles.
        cols = range(max(0, ceil(min(u, ub, uc))), min(width, floor(max(u, ub, uc)) + 1))
        for j in range(max(0, ceil(min(v, vb, vc))), min(height, floor(max(v, vb, vc)) + 1)):
            for i in cols:
                m = ((i - u) * (vc - v) - (j - v) * (uc - u)) / det
                n = ((j - v) * (ub - u) - (i - u) * (vb - v)) / det
                if m < 0 or n < 0 or m + n > 1:
                    continue
                w = 1 - m - n
                strength = _lamp(w * x + m * xb + n * xc, w * y + m * yb + n * yc, w * z + m * zb + n * zc)
                offset = j * width + i
                covered.add(offset)
                mask[offset] = max(mask[offset], strength)
    # One gutter texel on each side of a UV seam keeps bilinear sampling
    # from cutting black lines through the eyes. Never grow across the rim.
    for offset in covered:
        if not mask[offset]:
            continue
        row, col = divmod(offset, width)
        for j in range(max(0, row - 1), min(height, row + 2)):
            for i in range(max(0, col - 1), min(width, col + 2)):
                target = j * width + i
                if target not in covered:
                    mask[target] = max(mask[target], mask[offset])
    if not any(mask):
        raise ValueError("Robot lamp slots did not map to any texels")
    return mask
