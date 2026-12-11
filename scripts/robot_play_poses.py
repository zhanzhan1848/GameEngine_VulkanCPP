#!/usr/bin/env python3
"""Append the default robot's in-place idle, airborne, and landing clips to its GLB."""

import argparse
import json
import math
from pathlib import Path
import struct


# Pitch offsets in each joint's local frame. The character controller owns
# the world-space jump. The hips channel adds only a small landing compression.
POSES = (
    ("robot_idle", (0.0, 0.8, 1.6), {
        "Spine": (0.0, 2.0, 0.0),
        "LeftArm": (0.0, -3.0, 0.0),
        "RightArm": (0.0, -3.0, 0.0),
    }, None),
    ("robot_airborne", (0.0, 0.18, 0.45), {
        "LeftUpLeg": (-10.0, -33.0, -9.0),
        "RightUpLeg": (-6.0, -24.0, -7.0),
        "LeftLeg": (13.0, 55.0, 12.0),
        "RightLeg": (10.0, 47.0, 10.0),
        "LeftArm": (-14.0, -32.0, -10.0),
        "RightArm": (-14.0, -32.0, -10.0),
    }, None),
    ("robot_land", (0.0, 0.10, 0.32), {
        "LeftUpLeg": (-8.0, -17.0, 0.0),
        "RightUpLeg": (-8.0, -17.0, 0.0),
        "LeftLeg": (10.0, 32.0, 0.0),
        "RightLeg": (10.0, 32.0, 0.0),
        "LeftFoot": (-2.0, -15.0, 0.0),
        "RightFoot": (-2.0, -15.0, 0.0),
        "Spine": (3.0, 9.0, 0.0),
    }, (0.0, -0.03, 0.0)),
)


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.source.resolve() == args.output.resolve():
        parser.error("choose a separate output GLB")

    with args.source.open("rb") as f:
        magic, version, _, json_size, tag = struct.unpack("<4sIII4s", f.read(20))
        if (magic, version, tag) != (b"glTF", 2, b"JSON"):
            parser.error("source must be a glTF 2.0 binary")
        document = json.loads(f.read(json_size))
        bin_size, bin_tag = struct.unpack("<I4s", f.read(8))
        if bin_tag != b"BIN\0":
            parser.error("source must contain an embedded buffer")
        binary = bytearray(f.read(bin_size))

    joint_by_name = {node["name"]: index for index, node in enumerate(document["nodes"])}
    pose_names = {pose[0] for pose in POSES}
    if any(clip["name"] in pose_names for clip in document["animations"]):
        parser.error("source already has the default play poses")

    for name, times, offsets, hips_y in POSES:
        animation = {"name": name, "samplers": [], "channels": []}
        key_times = append_accessor(document, binary, times, 1)

        for joint, offsets_deg in offsets.items():
            node = joint_by_name[joint]
            x, y, z, w = document["nodes"][node].get("rotation", (0, 0, 0, 1))
            quaternions = []
            for angle in offsets_deg:
                sine, cosine = math.sin(math.radians(angle) / 2), math.cos(math.radians(angle) / 2)
                q = (x * cosine + w * sine, y * cosine + z * sine,
                     z * cosine - y * sine, w * cosine - x * sine)
                norm = math.hypot(*q)
                quaternions.extend(v / norm for v in q)
            output = append_accessor(document, binary, quaternions, 4)
            animation["channels"].append({"sampler": len(animation["samplers"]),
                                          "target": {"node": node, "path": "rotation"}})
            animation["samplers"].append({"input": key_times, "output": output, "interpolation": "LINEAR"})

        if hips_y:
            node = joint_by_name["Hips"]
            x, y, z = document["nodes"][node]["translation"]
            # The source Armature parent uses centimetres for joint-local translation.
            positions = tuple(value for dy in hips_y for value in (x, y + dy * 100, z))
            output = append_accessor(document, binary, positions, 3)
            animation["channels"].append({"sampler": len(animation["samplers"]),
                                          "target": {"node": node, "path": "translation"}})
            animation["samplers"].append({"input": key_times, "output": output, "interpolation": "LINEAR"})
        document["animations"].append(animation)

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
