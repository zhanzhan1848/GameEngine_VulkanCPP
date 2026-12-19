#!/usr/bin/env python3
"""Rebuild the small, skinned Pages LOD from the default Play robot.

From the checkout root, with NumPy, Pillow, a C++ compiler and meshoptimizer
available, fetch the source as described in asset-manifests/README.md and run

    python3 wasm/robot/cook.py EngineTest/assets/robots/robot_v1_zoned.glb
    python3 scripts/generate_dawn_web_manifest.py

The RBT1 payload is little-endian. Header, vertices and uint16 indices are
followed by five clips containing 3x4 skinning matrices in glTF joint order.
"""

import argparse
import ctypes as ct
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from robot_play_emission import _lamp
from robot_play_poses import read_glb


def simplify(tmp, indices, positions, normals, colors, lamp):
    # Use the same source as ContentTools, including on systems where the
    # ContentTools shared library is not available. Keep the narrow recessed
    # light strips and their one-ring neighbours at full resolution.
    lib = tmp / "simplifier.so"
    subprocess.run(["c++", "-std=c++17", "-O2", "-fPIC", "-shared",
                    ROOT / "third_party/meshoptimizer/src/simplifier.cpp", "-o", lib], check=True)
    reduce = ct.CDLL(str(lib)).meshopt_simplifyWithAttributes
    ptr, size = ct.c_void_p, ct.c_size_t
    reduce.restype = size
    reduce.argtypes = [ptr, ptr, size, ptr, size, size, ptr, size, ptr, size,
                       ptr, size, ct.c_float, ct.c_uint, ptr]
    attrs = np.column_stack((normals, colors)).astype("f4")
    weights = np.array([.003] * 3 + [.025] * 3, dtype="f4")
    locked = np.zeros(len(positions), dtype="u1")
    faces = indices.reshape(-1, 3)
    locked[faces[np.any(lamp[faces], axis=1)]] = 1
    out = np.empty_like(indices)
    count = reduce(out.ctypes.data, indices.ctypes.data, len(indices), positions.ctypes.data,
                   len(positions), positions.strides[0], attrs.ctypes.data, attrs.strides[0],
                   weights.ctypes.data, len(weights), locked.ctypes.data,
                   36000 * 3, .012, 1 << 5, None)  # meshopt_SimplifyPermissive
    keep, remap = np.unique(out[:count], return_inverse=True)
    if len(keep) >= 65536 or count < 3:
        raise ValueError("Unexpected robot LOD size")
    return keep, remap.astype("<u2")


def armor(doc, binary, uv):
    # Sample the Play albedo ramp from scripts/prepare_default_play.py at
    # glTF UVs, before the desktop shader's vertical flip. Store linear RGB.
    base = doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"]
    image = doc["images"][doc["textures"][base]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    start = view["byteOffset"]
    tex = Image.open(io.BytesIO(binary[start:start + view["byteLength"]])).convert("RGB")
    texels = np.array(tex)
    x, y = np.clip(uv * tex.size - .5, 0, np.array(tex.size) - 1).T
    i, j = np.minimum(x.astype(int), tex.width - 2), np.minimum(y.astype(int), tex.height - 2)
    tx, ty = (x - i)[:, None], (y - j)[:, None]
    top = texels[j, i] * (1 - tx) + texels[j, i + 1] * tx
    bottom = texels[j + 1, i] * (1 - tx) + texels[j + 1, i + 1] * tx
    srgb = np.clip(([22, 32, 45] + (top * (1 - ty) + bottom * ty) * [137/184, 148/184, 149/184]) / 255, 0, 1)
    return np.where(srgb < .04045, srgb / 12.92, ((srgb + .055) / 1.055) ** 2.4)


def local_matrix(translation=(0, 0, 0), rotation=(0, 0, 0, 1), scale=(1, 1, 1)):
    x, y, z, w = rotation / np.linalg.norm(rotation)
    matrix = np.eye(4)
    matrix[:3, :3] = np.array([
        [1 - 2*(y*y + z*z), 2*(x*y - z*w), 2*(x*z + y*w)],
        [2*(x*y + z*w), 1 - 2*(x*x + z*z), 2*(y*z - x*w)],
        [2*(x*z - y*w), 2*(y*z + x*w), 1 - 2*(x*x + y*y)],
    ]) * scale
    matrix[:3, 3] = translation
    return matrix


def animate(doc, read, stream):
    skin, = doc["skins"]
    nodes = doc["nodes"]
    joints = skin["joints"]
    if len(joints) != 24 or [nodes[joints[i]]["name"] for i in (0, 2, 5, 16)] != [
            "Hips", "Spine01", "Head", "LeftUpLeg"]:
        raise ValueError("Play rig changed")
    inverse_bind = read(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    bind = [{k: v for k, v in n.items() if k in ("translation", "rotation", "scale")} for n in nodes]
    parents = {c: i for i, node in enumerate(nodes) for c in node.get("children", [])}

    def palette(pose):
        cache = {}

        def world(i):
            if i not in cache:
                matrix = local_matrix(**pose[i])
                cache[i] = world(parents[i]) @ matrix if i in parents else matrix
            return cache[i]

        return (np.array([world(j) for j in joints]) @ inverse_bind)[:, :3, :]

    if not np.allclose(palette(bind), np.eye(4)[:3], atol=1e-5):
        raise ValueError("Bind and inverse bind disagree")
    # Uniform samples include both ends. Align with the walk's 24 Hz keys
    # and sample the shorter custom gestures more densely for matrix lerp.
    for index, steps in [(0, 25), (1, 32), (2, 18), (3, 16), (6, 26)]:
        clip = doc["animations"][index]
        tracks = []
        for channel in clip["channels"]:
            sampler = clip["samplers"][channel["sampler"]]
            interpolation = sampler.get("interpolation", "LINEAR")
            if interpolation not in ("LINEAR", "STEP"):
                raise ValueError("Unexpected interpolation")
            target = channel["target"]
            tracks.append((target["node"], target["path"], read(sampler["input"]), read(sampler["output"]), interpolation))
        duration = max(times[-1] for _, _, times, _, _ in tracks)
        stream.write(struct.pack("<fI", duration, steps + 1))
        for time in np.linspace(0, duration, steps + 1):
            pose = [dict(n) for n in bind]
            for joint, name, times, values, interpolation in tracks:
                i = max(0, np.searchsorted(times, time, side="right") - 1)
                if interpolation == "STEP":
                    pose[joint][name] = values[i]
                    continue
                j = min(i + 1, len(times) - 1)
                f = 0 if i == j else (time - times[i]) / (times[j] - times[i])
                a, b = values[i], values[j]
                if name == "rotation":
                    if a @ b < 0:
                        b = -b
                    angle = math.acos(min(1., a @ b))
                    if angle > 1e-4:
                        # local_matrix normalizes, so omit the common 1/sin.
                        pose[joint][name] = a * math.sin((1-f)*angle) + b * math.sin(f*angle)
                        continue
                pose[joint][name] = a * (1 - f) + b * f
            stream.write(palette(pose).astype("<f4").tobytes())


def cook(source, tmp):
    inventory = json.loads((ROOT / "asset-manifests/robot.json").read_text())
    asset = next(a for a in inventory["assets"] if a["id"] == "robot-v1")
    if hashlib.sha256(source.read_bytes()).hexdigest() != asset["sha256"]:
        raise ValueError("Use the original manifest-pinned Play robot")
    posed = tmp / "posed.glb"
    subprocess.run([sys.executable, ROOT / "scripts/robot_play_poses.py", source, posed], check=True)
    doc, binary = read_glb(posed)

    def read(index):
        accessor = doc["accessors"][index]
        view = doc["bufferViews"][accessor["bufferView"]]
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[accessor["type"]]
        dtype = {5126: "<f4", 5125: "<u4", 5121: "u1"}[accessor["componentType"]]
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        result = np.frombuffer(binary, dtype, accessor["count"] * width, start)
        return result if width == 1 else result.reshape(-1, width)

    primitive, = doc["meshes"][0]["primitives"]
    attrs = {k: read(v) for k, v in primitive["attributes"].items()}
    positions, normals = attrs["POSITION"], attrs["NORMAL"]
    colors = armor(doc, binary, attrs["TEXCOORD_0"])
    lamp = np.array([_lamp(*v) for v in positions.tolist()], dtype="u1")
    keep, indices = simplify(tmp, read(primitive["indices"]), positions, normals, colors, lamp)
    vertices = np.empty(len(keep), dtype=[("position", "<3f4"), ("normal", "3i1"), ("lamp", "u1"),
                                          ("joints", "4u1"), ("weights", "4u1"), ("color", "4u1")])
    vertices["position"] = positions[keep]
    vertices["normal"] = np.rint(normals[keep] * 127)
    vertices["lamp"] = lamp[keep]
    vertices["joints"] = attrs["JOINTS_0"][keep]
    weights = attrs["WEIGHTS_0"][keep]
    # Quantize cumulative weights, retaining an exact sum of 255.
    cdf = np.cumsum(weights / weights.sum(axis=1, keepdims=True), axis=1)
    vertices["weights"] = np.diff(np.rint(cdf * 255), prepend=0, axis=1)
    vertices["color"][:, :3] = np.rint(colors[keep] * 255)
    vertices["color"][:, 3] = 255
    stream = io.BytesIO()
    stream.write(struct.pack("<4sII", b"RBT1", len(keep), len(indices)))
    stream.write(vertices.tobytes())
    stream.write(indices.tobytes())
    animate(doc, read, stream)
    print(f"{len(keep)} vertices, {len(indices) // 3} triangles, {stream.tell()} bytes")
    return stream.getvalue()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("robot.play"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="web-play-robot-") as tmp:
        args.output.write_bytes(cook(args.source, Path(tmp)))
