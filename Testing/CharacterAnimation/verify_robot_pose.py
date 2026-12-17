#!/usr/bin/env python3
"""Compare cooked robot skinning with the source GLB at authored keyframes."""

import argparse
from bisect import bisect_right
import ctypes as c
import json
import math
from pathlib import Path
import struct


def multiply(a, b):
    return tuple(sum(a[k * 4 + row] * b[col * 4 + k] for k in range(4))
                 for col in range(4) for row in range(4))


def node_matrix(node):
    x, y, z, w = node.get("rotation", (0, 0, 0, 1))
    sx, sy, sz = node.get("scale", (1, 1, 1))
    tx, ty, tz = node.get("translation", (0, 0, 0))
    return (
        sx * (1 - 2 * (y*y + z*z)), sx * 2 * (x*y + w*z), sx * 2 * (x*z - w*y), 0,
        sy * 2 * (x*y - w*z), sy * (1 - 2 * (x*x + z*z)), sy * 2 * (y*z + w*x), 0,
        sz * 2 * (x*z + w*y), sz * 2 * (y*z - w*x), sz * (1 - 2 * (x*x + y*y)), 0,
        tx, ty, tz, 1,
    )


def sample_channel(time, times, values, interpolation, rotation):
    right = bisect_right(times, time)
    if right == 0:
        return values[0]
    if right == len(times) or interpolation == "STEP":
        return values[right - 1]
    assert interpolation == "LINEAR"
    left = right - 1
    t = (time - times[left]) / (times[right] - times[left])
    a, b = values[left], values[right]
    if not rotation:
        return tuple((1 - t) * x + t * y for x, y in zip(a, b))
    dot = sum(x * y for x, y in zip(a, b))
    if dot < 0:
        b = tuple(-x for x in b)
        dot = -dot
    if dot > 0.999999:
        weights = 1 - t, t
    else:
        angle = math.acos(dot)
        weights = math.sin((1 - t) * angle) / math.sin(angle), math.sin(t * angle) / math.sin(angle)
    result = tuple(weights[0] * x + weights[1] * y for x, y in zip(a, b))
    length = math.hypot(*result)
    return tuple(x / length for x in result)


def source_poses(path, clip_index=0):
    with path.open("rb") as source:
        size, = struct.unpack_from("<I", source.read(20), 12)
        asset = json.loads(source.read(size))
        source.read(8)
        data = source.read()

    def accessor(index):
        acc = asset["accessors"][index]
        view = asset["bufferViews"][acc["bufferView"]]
        n = {"VEC3": 3, "VEC4": 4, "SCALAR": 1, "MAT4": 16}[acc["type"]]
        layout = struct.Struct(f"<{n}f")
        start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        stride = view.get("byteStride", layout.size)
        assert acc["componentType"] == 5126
        return [layout.unpack_from(data, start + stride * i) for i in range(acc["count"])]

    clip = asset["animations"][clip_index]
    skin, = asset["skins"]
    weighted = skin["joints"]
    joint_names = [asset["nodes"][joint]["name"] for joint in weighted]
    inverse_binds = accessor(skin["inverseBindMatrices"])
    channels = []
    for channel in clip["channels"]:
        target = channel["target"]
        sampler = clip["samplers"][channel["sampler"]]
        channels.append((target["node"], target["path"], [x[0] for x in accessor(sampler["input"])],
                         accessor(sampler["output"]), sampler.get("interpolation", "LINEAR")))

    primary_times = max((times for _, _, times, _, _ in channels), key=len)
    results = []
    for key in sorted({0, len(primary_times) // 4, len(primary_times) // 2, len(primary_times) - 1}):
        time = primary_times[key]
        nodes = [dict(node) for node in asset["nodes"]]
        for node, property_name, times, values, interpolation in channels:
            nodes[node][property_name] = sample_channel(time, times, values, interpolation,
                                                       property_name == "rotation")

        globals_by_node = {}
        pending = [(node, None) for node in asset["scenes"][asset.get("scene", 0)]["nodes"]]
        while pending:
            index, parent = pending.pop()
            node = nodes[index]
            local = node_matrix(node)
            pose = local if parent is None else multiply(parent, local)
            globals_by_node[index] = pose
            pending.extend((child, pose) for child in node.get("children", ()))
        results.append((time, [multiply(globals_by_node[j], bind) for j, bind in zip(weighted, inverse_binds)]))
    return joint_names, results


def verify_body_size(path):
    with path.open("rb") as mesh:
        def uint():
            return struct.unpack("<I", mesh.read(4))[0]

        def skip_string():
            mesh.seek(uint(), 1)

        skip_string()  # scene name
        for _ in range(3 * uint()):  # name, diffuse, and normal per material
            skip_string()
        assert uint() > 0, "expected at least one LOD"
        skip_string()  # LOD0 group name
        assert uint() == 1, "expected one LOD0 robot submesh"
        skip_string()  # submesh name
        lod, _, _, _, vertices, _, _, _ = struct.unpack("<7If", mesh.read(32))
        assert lod == 0 and vertices == 600_000, (lod, vertices)
        floor, top = math.inf, -math.inf
        for _, y, _ in struct.iter_unpack("<3f", mesh.read(12 * vertices)):
            floor, top = min(floor, y), max(top, y)
        assert abs(floor) < 0.001 and abs(top - floor - 1.8) < 0.001, (floor, top)
        print(f"{path.name}: LOD0 {vertices:,} vertices, floor {floor:.6f} m, height {top - floor:.6f} m")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("glb", type=Path)
    parser.add_argument("--skeleton", type=Path, required=True)
    parser.add_argument("--anims", type=Path, required=True)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--clip", type=int, default=0)
    parser.add_argument("--body-mesh", type=Path, help="Verify the default robot's unit-scale bounds in the cooked mesh")
    args = parser.parse_args()
    if args.body_mesh:
        verify_body_size(args.body_mesh)
    engine = c.CDLL(str(args.engine.resolve()))
    engine.CreateSkeletonResourceFromFile.argtypes = [c.c_char_p]
    engine.CreateSkeletonResourceFromFile.restype = c.c_uint64
    engine.CreateAnimationResourceFromFile.argtypes = [c.c_char_p, c.POINTER(c.c_uint32)]
    engine.CreateAnimationResourceFromFile.restype = c.c_uint64
    engine.GetSkeletonJointCount.argtypes = [c.c_uint64]
    engine.GetSkeletonJointCount.restype = c.c_uint32
    engine.GetSkeletonJointName.argtypes = [c.c_uint64, c.c_uint32, c.c_char_p, c.c_uint32]
    engine.GetSkeletonJointName.restype = c.c_uint32
    engine.EvaluateAnimation.argtypes = [c.c_uint64, c.c_uint64, c.c_uint32, c.c_float,
                                          c.POINTER(c.c_float), c.c_uint32]
    engine.EvaluateAnimation.restype = c.c_uint32

    skeleton = engine.CreateSkeletonResourceFromFile(str(args.skeleton.resolve()).encode())
    clip_count = c.c_uint32()
    animations = engine.CreateAnimationResourceFromFile(str(args.anims.resolve()).encode(), c.byref(clip_count))
    names, poses = source_poses(args.glb, args.clip)
    joint_count = engine.GetSkeletonJointCount(skeleton)
    assert joint_count == len(names) + 1 and 0 <= args.clip < clip_count.value
    name = c.create_string_buffer(256)
    for j, expected in enumerate([*names, "Armature"]):
        assert engine.GetSkeletonJointName(skeleton, j, name, len(name)) > 0
        assert name.value.decode() == expected
    matrices = (c.c_float * (16 * joint_count))()
    max_error = 0.0
    for time, expected in poses:
        assert engine.EvaluateAnimation(skeleton, animations, args.clip, time, matrices, len(matrices)) == joint_count
        for j, matrix in enumerate(expected):
            for k, component in enumerate(matrix):
                actual = matrices[j * 16 + k]
                assert math.isfinite(actual)
                difference = abs(actual - component)
                assert difference <= 1e-4, (time, names[j], k, actual, component)
                max_error = max(max_error, difference)
    print(f"{args.glb.name} clip {args.clip}: {len(names)} skin joints, {len(poses)} keyframes, max matrix error {max_error:.3g}")


if __name__ == "__main__":
    main()
