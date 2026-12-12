#!/usr/bin/env python3
"""Build the default Play robot's in-place gestures, jump poses and Meshy run."""

import argparse
import json
import math
from pathlib import Path
import struct


# Degrees about the rig's bind-space X/Y/Z axes (pitch, yaw, roll). The
# forearm inherits upper-arm motion. All gestures depart from and return to
# the same relaxed stance, keeping the feet planted and the root stationary.
REST = {
    "LeftArm": (4, 0, -21), "RightArm": (4, 0, 21),
    "LeftForeArm": (-11, 0, -5), "RightForeArm": (-11, 0, 5),
}


def stance(**angles):
    return {**REST, **angles}


def wave(roll, wrist):
    return stance(Spine=(0, -7, 3), Head=(-3, 6, -7),
                  RightArm=(-8, 24, -51), RightForeArm=(0, 0, roll),
                  RightHand=(-45, -78, 13 - wrist * .7))


def scan(yaw, pitch):
    return stance(Spine=(3, yaw * .35, -2), Head=(pitch, yaw * .65, 2),
                  LeftArm=(-24, -6, -20), LeftForeArm=(-92, -56, -10),
                  LeftHand=(8, 15, 18), RightArm=(10, 0, 18))


# Each key is (seconds, joint offsets, optional hip height delta in metres).
# Clip 0 is Meshy's walk. Preserve 1..3 for projects using the original kit.
POSES = {
    "robot_idle": [
        (0, REST),
        (.8, stance(Spine=(-1.6, 1, 0), Head=(1, 3, 0), LeftArm=(3, 0, -20), RightArm=(5, 0, 20))),
        (1.6, stance(Head=(0, 2, 0))),
        (2.4, stance(Spine=(-1.3, -1, 0), Head=(1, -3, 0), LeftArm=(5, 0, -20), RightArm=(3, 0, 20))),
        (3.2, REST),
    ],
    "robot_airborne": [
        (0, stance(LeftUpLeg=-10, RightUpLeg=-6, LeftLeg=13, RightLeg=10,
                   LeftArm=(-14, 0, -9), RightArm=(-14, 0, 9))),
        (.18, stance(LeftUpLeg=-33, RightUpLeg=-24, LeftLeg=55, RightLeg=47,
                     LeftArm=(20, 0, 6), RightArm=(-34, 0, 1), Spine=5)),
        (.45, stance(LeftUpLeg=-9, RightUpLeg=-7, LeftLeg=12, RightLeg=10,
                     LeftArm=(-10, 0, -6), RightArm=(-10, 0, 6))),
    ],
    "robot_land": [
        (0, stance(LeftUpLeg=-8, RightUpLeg=-8, LeftLeg=10, RightLeg=10,
                   LeftFoot=-2, RightFoot=-2, Spine=3, LeftArm=(-10, 0, -6), RightArm=(-10, 0, 6))),
        (.10, stance(LeftUpLeg=-17, RightUpLeg=-17, LeftLeg=32, RightLeg=32,
                     LeftFoot=-15, RightFoot=-15, Spine=9,
                     LeftArm=(13, 0, -10), RightArm=(13, 0, 10)), -.03),
        (.32, REST),
    ],
    "robot_wave": [
        (0, REST),
        (.16, stance(RightArm=(-11, 10, -7), RightForeArm=(-15, 0, -40), Head=(0, -5, 0))),
        (.40, wave(-96, -11)), (.60, wave(-66, 12)), (.82, wave(-99, -14)),
        (1.04, wave(-66, 12)), (1.26, wave(-94, -10)), (1.40, wave(-91, 0)),
        (1.62, stance(RightArm=(-12, 13, -5), RightForeArm=(-17, 0, -48))),
        (1.80, REST),
    ],
    "robot_scan": [
        (0, REST), (.38, scan(15, 23)), (.62, scan(15, 23)),
        (.95, scan(-43, -4)), (1.22, scan(-43, -4)), (1.65, scan(40, -2)),
        (1.89, scan(40, -2)), (2.10, scan(10, 12)), (2.40, REST),
    ],
    "robot_cast": [
        (0, REST),
        (.10, stance(Spine=(-4, 14, 0), RightArm=(19, 0, -5), RightForeArm=(-83, 17, 5))),
        (.23, stance(Spine=(9, 25, 0), Head=(-7, -21, 0), RightArm=(-90, 0, 17),
                     RightForeArm=(-12, -7, 6), RightHand=(32, 0, 0), LeftArm=(23, 0, -10))),
        (.34, stance(Spine=(6, 19, 0), Head=(-5, -14, 0), RightArm=(-85, 0, 19),
                     RightForeArm=(-15, -6, 6), RightHand=(14, 0, 0))),
        (.50, stance(Spine=(3, 8, 0), RightArm=(-25, 0, 18), RightForeArm=(-40, 0, 5))),
        (.65, REST),
    ],
}


def multiply(a, b):
    x, y, z, w = a
    i, j, k, r = b
    return (w*i + x*r + y*k - z*j, w*j - x*k + y*r + z*i,
            w*k + x*j - y*i + z*r, w*r - x*i - y*j - z*k)


def rotation(angles):
    if isinstance(angles, (int, float)):
        angles = (angles, 0, 0)
    x, y, z = (math.radians(a) / 2 for a in angles)
    return multiply((0, math.sin(y), 0, math.cos(y)),
                    multiply((math.sin(x), 0, 0, math.cos(x)), (0, 0, math.sin(z), math.cos(z))))


def append_accessor(document, binary, values, width):
    view = len(document["bufferViews"])
    size = len(values) * 4
    document["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": size})
    binary.extend(struct.pack(f"<{len(values)}f", *values))
    index = len(document["accessors"])
    accessor = {"bufferView": view, "componentType": 5126, "count": len(values) // width,
                "type": {1: "SCALAR", 3: "VEC3", 4: "VEC4"}[width]}
    if width == 1:
        accessor.update(min=[min(values)], max=[max(values)])
    document["accessors"].append(accessor)
    return index


def read_glb(path):
    with path.open("rb") as f:
        magic, version, _, json_size, tag = struct.unpack("<4sIII4s", f.read(20))
        if (magic, version, tag) != (b"glTF", 2, b"JSON"):
            raise ValueError(f"Expected a glTF 2.0 binary: {path}")
        document = json.loads(f.read(json_size))
        bin_size, bin_tag = struct.unpack("<I4s", f.read(8))
        binary = bytearray(f.read(bin_size))
        if bin_tag != b"BIN\0" or len(binary) != bin_size:
            raise ValueError(f"Missing or incomplete GLB buffer: {path}")
        return document, binary


def append_run(document, binary, joints, path):
    # The pinned run GLB contains another 20+ MB of geometry and images.
    # Import only its animation tracks, resolving joints by name.
    source, data = read_glb(path)
    clip, = source["animations"]
    for channel in clip["channels"]:
        target = channel["target"]
        target["node"] = joints[source["nodes"][target["node"]]["name"]]
    copied = {}
    for sampler in clip["samplers"]:
        for key in ("input", "output"):
            index = sampler[key]
            if index not in copied:
                acc = source["accessors"][index]
                view = source["bufferViews"][acc["bufferView"]]
                if view["buffer"] != 0 or "sparse" in acc:
                    raise ValueError("Expected embedded Meshy run tracks")
                start = view.get("byteOffset", 0)
                copied[index] = len(document["accessors"])
                document["accessors"].append(dict(acc, bufferView=len(document["bufferViews"])))
                document["bufferViews"].append(dict(view, byteOffset=len(binary)))
                binary.extend(data[start:start + view["byteLength"]])
                binary.extend(b"\0" * (-len(binary) % 4))
            sampler[key] = copied[index]
    clip["name"] = "robot_run"
    document["animations"].append(clip)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--run", type=Path, help="Meshy run GLB for the same rig (clip 7)")
    args = parser.parse_args()
    if args.output.resolve() in (args.source.resolve(), args.run and args.run.resolve()):
        parser.error("choose a separate output GLB")

    document, binary = read_glb(args.source)
    nodes = document["nodes"]
    joints = {node["name"]: index for index, node in enumerate(nodes)}
    if len(document["animations"]) != 1 or len(joints) != len(nodes):
        parser.error("expected the Meshy body with one walk animation and unique joint names")

    # Convert offsets about the character axes to each joint's parent frame.
    # The two shoulders have very different bind rotations on the Meshy rig.
    parents = {child: i for i, node in enumerate(nodes) for child in node.get("children", [])}

    def parent_rotation(index):
        if index not in parents:
            return (0, 0, 0, 1)
        parent = parents[index]
        return multiply(parent_rotation(parent), nodes[parent].get("rotation", (0, 0, 0, 1)))

    for name, frames in POSES.items():
        animation = {"name": name, "samplers": [], "channels": []}
        key_times = append_accessor(document, binary, [frame[0] for frame in frames], 1)

        def add_track(node, path, output):
            animation["channels"].append({"sampler": len(animation["samplers"]),
                                          "target": {"node": node, "path": path}})
            animation["samplers"].append({"input": key_times, "output": output, "interpolation": "LINEAR"})

        for joint in sorted({joint for frame in frames for joint in frame[1]}):
            node = joints[joint]
            parent = parent_rotation(node)
            x, y, z, w = parent
            bind = multiply(parent, nodes[node].get("rotation", (0, 0, 0, 1)))
            quaternions = []
            for frame in frames:
                offset = rotation(frame[1].get(joint, 0))
                q = multiply((-x, -y, -z, w), multiply(offset, bind))
                norm = math.hypot(*q)
                quaternions.extend(v / norm for v in q)
            add_track(node, "rotation", append_accessor(document, binary, quaternions, 4))

        if any(len(frame) == 3 for frame in frames):
            node = joints["Hips"]
            x, y, z = nodes[node]["translation"]
            # The source Armature parent uses centimetres for joint-local translation.
            positions = [(x, y + (frame[2] * 100 if len(frame) == 3 else 0), z) for frame in frames]
            add_track(node, "translation", append_accessor(document, binary, sum(positions, ()), 3))
        document["animations"].append(animation)

    if args.run:
        append_run(document, binary, joints, args.run)
    document["buffers"][0]["byteLength"] = len(binary)
    doc = json.dumps(document, separators=(",", ":")).encode()
    doc += b" " * (-len(doc) % 4)
    with args.output.open("wb") as f:
        f.write(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(doc) + len(binary), len(doc), b"JSON"))
        f.write(doc)
        f.write(struct.pack("<I4s", len(binary), b"BIN\0"))
        f.write(binary)


if __name__ == "__main__":
    main()
