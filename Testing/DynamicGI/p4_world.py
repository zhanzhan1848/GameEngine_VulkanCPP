"""Cook a 320 m Kenney dungeon for the P4 sparse world-light trajectories.

Run python3 Testing/DynamicGI/p4_world.py OUT --cook /path/to/ContentToolsCLI.
Lights are supplied separately by p4_trajectory, as in the two-room replay.
"""
import argparse
import hashlib
import json
import math
import struct
from pathlib import Path

if __package__:
    from . import two_room
else:
    import two_room


TILES = Path(__file__).resolve().parents[2] / "EngineTest/assets/Processed/kenney_dungeon_tiles"
FLOOR = 0.65
LANES = (22, 38, 46)
HALL = "corridor-wide"
CROSS = "corridor-wide-intersection"


def read_tile(data):
    # These two single-mesh Kenney assets share the same colormap material header.
    _, stride, count, size, kind, topology = struct.unpack_from("<iIIIII", data, 73)
    if (stride, kind, topology) != (24, 3, 4):
        raise ValueError("Expected a static Kenney triangle mesh with UVs")
    points = list(struct.iter_unpack("<fff", data[97:97 + 12 * count]))
    elements = (97 + 12 * count + 15) & ~15
    start = (elements + stride * count + 15) & ~15
    # The source exports both windings. The first face is the outward face.
    # Rebuild flat normals and planar UVs for the constant material. The source
    # palette maps many faces to one texel, giving degenerate tangent frames.
    seen = set()
    vertices = []
    for face in struct.iter_unpack("<HHH", data[start:start + 2 * size]):
        key = tuple(sorted(face))
        if key in seen:
            continue
        seen.add(key)
        a, b, c = (points[i] for i in face)
        x, y, z = (q - p for p, q in zip(a, b))
        u, v, w = (q - p for p, q in zip(a, c))
        cross = (y*w - z*v, z*u - x*w, x*v - y*u)
        length = math.hypot(*cross)
        if not length:
            continue
        normal = tuple(k / length for k in cross)
        axis = max(range(3), key=lambda k: abs(normal[k]))
        for p in (a, b, c):
            vertices.append((p, normal, (p[(axis + 1) % 3], p[(axis + 2) % 3])))
    return vertices


def layout():
    # Entrance at x=-2. Cross streets connect the three 8 m corridors.
    for z in range(0, 313, 8):
        if z % 80 == 0:
            for x in range(-2 if not z else 22, 47, 8):
                yield CROSS if x in LANES else HALL, x, z, False
        else:
            for x in LANES:
                yield HALL, x, z, True


def meshes(tiles):
    # Bake world-space positions. The test host submits identity transforms.
    for tile, cx, cz, along_z in layout():
        pos, norm, uv = [], [], []
        for (x, y, z), (nx, ny, nz), tex in tiles[tile]:
            if along_z:
                x, z = -z, x
                nx, nz = -nz, nx
            pos.append((x + cx, y + FLOOR, z + cz))
            norm.append((nx, ny, nz))
            uv.append(tex)
        indices = [(i,) for i in range(len(pos))]
        yield f"{tile}_{cx}_{cz}", "grey", pos, norm, uv, indices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cook", type=Path, help="path to ContentToolsCLI")
    args = parser.parse_args()
    raw = {tile: (TILES / f"{tile}.engine_mesh").read_bytes() for tile in (HALL, CROSS)}
    tiles = {name: read_tile(blob) for name, blob in raw.items()}
    out = two_room.create_output(args.output)
    two_room.write_gltf(out, meshes(tiles))
    for name in ("lights.txt", "empty-lights.txt"):
        (out / name).write_text("world-lights-v1\n")
    result = dict(p4_world=True, floor_y=FLOOR, lanes_x=LANES,
                  receiver_positions=[[22, FLOOR, z] for z in (-0.5, 27.5, 307.5)],
                  tile_count=sum(1 for _ in layout()),
                  tile_sha256={k: hashlib.sha256(v).hexdigest() for k, v in raw.items()})
    (out / "reference.json").write_text(json.dumps(result, indent=2) + "\n")
    two_room.cook_scene(out, args.cook)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
