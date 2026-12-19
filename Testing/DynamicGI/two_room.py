"""Build the closed/open two-room fixture and its independent one-bounce reference.

Run with a new output directory. The optional ContentToolsCLI invocation cooks the
same metres, normals, UVs and sRGB materials that the CPU reference integrates.
"""
import argparse
import itertools
import json
import math
import struct
import subprocess
import zlib
from pathlib import Path


# Boxes use metres in the engine's Y-up frame. The red panel faces -Z.
BOXES = [
    ("floor", (-3, -0.12, -2), (3, 0, 2), "grey"),
    ("ceiling", (-3, 3, -2), (3, 3.12, 2), "black"),
    ("west", (-3.12, -0.12, -2.12), (-3, 3.12, 2.12), "black"),
    ("east", (3, -0.12, -2.12), (3.12, 3.12, 2.12), "black"),
    ("south", (-3, -0.12, -2.12), (3, 3.12, -2), "black"),
    ("north", (-3, -0.12, 2), (3, 3.12, 2.12), "black"),
    ("red_wall", (-2.8, 0.1, 1.9), (-0.2, 2.9, 1.99), "red"),
    ("partition", (-0.08, 0, -2), (0.08, 3, 0), "black"),
    ("lintel", (-0.08, 2.4, 0), (0.08, 3, 2), "black"),
    ("door", (-0.08, 0, 0), (0.08, 2.4, 2), "black"),
    ("control_floor", (4, -0.12, -1), (6, 0, 1), "grey"),
    ("control_ceiling", (4, 2, -1), (6, 2.12, 1), "black"),
    ("control_west", (3.88, -0.12, -1.12), (4, 2.12, 1.12), "black"),
    ("control_east", (6, -0.12, -1.12), (6.12, 2.12, 1.12), "black"),
    ("control_north", (4, -0.12, 1), (6, 2.12, 1.12), "black"),
    ("control_south", (4, -0.12, -1.12), (6, 2.12, -1), "black"),
]
COLORS = {"red": (231, 32, 20), "grey": (188, 188, 188), "black": (0, 0, 0)}
SOURCE = (-1.5, 1.5, -0.1)
RECEIVERS = {"corner": (1, 0, -0.25), "sealed": (5, 0, 0)}
C_IN, C_OUT = [math.cos(math.radians(a)) for a in (20, 30)]
FLUX = 100 * math.pi * (2 - C_IN - C_OUT)  # 100 cd on axis


def srgb(b):
    v = b / 255
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def occluded(a, b, boxes):
    # Clip the open segment against each box. Endpoint surfaces do not self-shadow.
    for _, lower, upper, _ in boxes:
        lo, hi = 1e-8, 1 - 1e-8
        for start, end, low, high in zip(a, b, lower, upper):
            delta = end - start
            if delta == 0:
                if not low <= start <= high:
                    break
            else:
                t0, t1 = sorted(((low - start) / delta, (high - start) / delta))
                lo, hi = max(lo, t0), min(hi, t1)
                if lo > hi:
                    break
        else:
            return True
    return False


def irradiance(point, normal, lights_on, source=SOURCE, direction=(0, 0, 1)):
    d = [s - p for s, p in zip(source, point)]
    r = math.hypot(*d)
    cosine = -sum(axis * v for axis, v in zip(direction, d)) / r
    weight = min(1, max(0, (cosine - C_OUT) / (C_IN - C_OUT)))
    cos_incidence = max(0, sum(n * v for n, v in zip(normal, d)) / r)
    return (100 if lights_on else 0) * weight**2 * (3 - 2 * weight) * cos_incidence / r**2


def reference(boxes, samples, lights_on, panel_diffuse=None, *, source=SOURCE, direction=(0, 0, 1)):
    if panel_diffuse is None:
        panel_diffuse = [srgb(c) for c in COLORS["red"]]
    _, low, high, _ = next(b for b in boxes if b[0] == "red_wall")
    area = (high[0] - low[0]) * (high[1] - low[1])
    accum = dict.fromkeys(RECEIVERS, 0.0)
    for i, j in itertools.product(range(samples), repeat=2):
        wall = (low[0] + (i + .5) * (high[0] - low[0]) / samples,
                low[1] + (j + .5) * (high[1] - low[1]) / samples, low[2])
        incident = irradiance(wall, (0, 0, -1), lights_on, source, direction)
        if not incident or occluded(source, wall, boxes):
            continue
        for name, p in RECEIVERS.items():
            if occluded(wall, p, boxes):
                continue
            r2 = math.dist(wall, p)**2
            # cos(wall)*cos(receiver)/r²; each Lambert reflection adds rho/pi.
            accum[name] += incident * (wall[2]-p[2]) * (wall[1]-p[1]) / r2**2
    return {name: [v * area / samples**2 * rho * srgb(188) / math.pi**2
                   for rho in panel_diffuse] for name, v in accum.items()}


def texture(path, rgb):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    # Match the production material array's canonical resolution. Unsupported
    # sizes resolve to its white default layer, even after a successful PNG load.
    size = 1024
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    rows = (b"\0" + bytes(rgb) * size) * size
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def box_meshes(boxes):
    for name, low, high, material in boxes:
        pos, norm, uv, indices = [], [], [], []
        for axis, sign in itertools.product(range(3), (-1, 1)):
            u, v = (axis + 1) % 3, (axis + 2) % 3
            if sign < 0:
                u, v = v, u
            base = len(pos)
            for a, b in ((0, 0), (1, 0), (1, 1), (0, 1)):
                p = list(low)
                p[axis] = (low if sign < 0 else high)[axis]
                p[u], p[v] = (low, high)[a][u], (low, high)[b][v]
                pos.append(p)
                norm.append([sign if i == axis else 0 for i in range(3)])
                uv.append((a, b))
            indices.extend((base+i,) for i in (0, 1, 2, 0, 2, 3))
        yield name, material, pos, norm, uv, indices


def write_geometry(out, boxes, panel_surface):
    write_gltf(out, box_meshes(boxes), panel_surface)


def write_gltf(out, primitives, panel_surface="red"):
    views, accessors, meshes, nodes, data = [], [], [], [], bytearray()

    def accessor(rows, kind, fmt, component):
        while len(data) % 4:
            data.append(0)
        offset = len(data)
        for row in rows:
            data.extend(struct.pack("<" + fmt * len(row), *row))
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(data)-offset})
        accessors.append({"bufferView": len(views)-1, "type": kind, "componentType": component,
                          "count": len(rows), "min": list(map(min, zip(*rows))),
                          "max": list(map(max, zip(*rows)))})
        return len(accessors)-1

    for name, material, pos, norm, uv, indices in primitives:
        attributes = {"POSITION": accessor(pos, "VEC3", "f", 5126),
                      "NORMAL": accessor(norm, "VEC3", "f", 5126),
                      "TEXCOORD_0": accessor(uv, "VEC2", "f", 5126)}
        primitive = {"attributes": attributes, "indices": accessor(indices, "SCALAR", "H", 5123),
                     "material": list(COLORS).index(material)}
        nodes.append({"mesh": len(meshes), "name": name})
        meshes.append({"name": name, "primitives": [primitive]})
    materials, images, textures = [], [], []
    for index, (name, rgb) in enumerate(COLORS.items()):
        panel_control = name == "red" and panel_surface != "red"
        basename = "panel_diffuse" if panel_control else name
        texture(out / (basename + ".png"), (255, 255, 255) if panel_control else rgb)
        images.append({"uri": basename + ".png"})
        textures.append({"source": index})
        materials.append({"name": name, "pbrMetallicRoughness": {"baseColorTexture": {"index": index},
                          "metallicFactor": 0, "roughnessFactor": 1}})
    if panel_surface != "red":
        # The existing separated-map importer and the glTF packed-ORM path
        # describe the same controls. Their texels and material factors agree.
        metallic = int(panel_surface in ("metal", "mirror"))
        roughness = 0 if panel_surface == "mirror" else 255
        texture(out / "panel_metallic.png", (255*metallic,)*3)
        texture(out / "panel_roughness.png", (roughness,)*3)
        texture(out / "panel_orm.png", (255, roughness, 255*metallic))
        images.append({"uri": "panel_orm.png"})
        textures.append({"source": len(images)-1})
        materials[0]["pbrMetallicRoughness"].update(
            metallicFactor=1, roughnessFactor=1, metallicRoughnessTexture={"index": len(textures)-1})
    asset = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}],
             "nodes": nodes, "meshes": meshes, "materials": materials, "textures": textures,
             "images": images, "buffers": [{"uri": "rooms.bin", "byteLength": len(data)}],
             "bufferViews": views, "accessors": accessors}
    (out / "rooms.gltf").write_text(json.dumps(asset))
    (out / "rooms.bin").write_bytes(data)


def create_output(output):
    out = output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    # The test host consumes this exact, black RGBE source through its regular IBL path.
    hdr = out / "textures/hdr/sunset.hdr"
    hdr.parent.mkdir(parents=True)
    hdr.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 32 +X 64\n"
                    + (bytes((2, 2, 0, 64)) + bytes((192, 0)) * 4) * 32)
    return out


def cook_scene(out, tool):
    if tool:
        subprocess.run([tool.resolve(), "--pipeline", "rooms.gltf", "rooms.model",
                        "--no-lod", "--no-remesh", "--gi-data"], cwd=out, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--panel-surface", choices=("red", "white", "metal", "mirror"), default="red")
    parser.add_argument("--closed", action="store_true")
    parser.add_argument("--dark", action="store_true")
    parser.add_argument("--cook", type=Path, help="path to ContentToolsCLI")
    args = parser.parse_args()
    out = create_output(args.output)
    boxes = [b for b in BOXES if b[0] != "door" or args.closed]
    write_geometry(out, boxes, args.panel_surface)
    panel_diffuse = ([srgb(c) for c in COLORS["red"]] if args.panel_surface == "red" else
                     [float(args.panel_surface == "white")] * 3)
    light = () if args.dark else (7002, 2, *SOURCE, 0, 0, 1, 1, 1, 1, FLUX, 0, C_IN, C_OUT, 1)
    (out / "lights.txt").write_text("world-lights-v1\n" + (" ".join(map(str, light)) + "\n" if light else ""))
    (out / "empty-lights.txt").write_text("world-lights-v1\n")
    coarse = reference(boxes, 48, not args.dark, panel_diffuse)
    fine = reference(boxes, 96, not args.dark, panel_diffuse)
    if fine["sealed"] != [0.0]*3 or any(irradiance(p, (0, 1, 0), not args.dark) for p in RECEIVERS.values()):
        raise ValueError("Control room leaks or receivers see the spotlight")
    for a, b in zip(coarse["corner"], fine["corner"]):
        if (args.closed or args.dark) and b != 0 or abs(a-b) > 0.025*abs(b):
            raise ValueError("One-bounce quadrature failed to converge")
    if any(panel_diffuse) and not (args.closed or args.dark) and fine["corner"][0] <= 0:
        raise ValueError("Open doorway failed to receive the red reflection")
    result = {"panel_surface": args.panel_surface, "panel_diffuse": panel_diffuse, "lights_on": not args.dark, "door_closed": args.closed, "receiver_positions": RECEIVERS,
              "red_panel_center_incident_lux": irradiance((-1.5, 1.5, 1.9), (0, 0, -1), not args.dark),
              "direct_receiver_lux": {n: 0.0 for n in RECEIVERS},
              "receiver_one_bounce_Lo_48": coarse, "receiver_one_bounce_Lo_96": fine}
    (out / "reference.json").write_text(json.dumps(result, indent=2) + "\n")
    cook_scene(out, args.cook)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
