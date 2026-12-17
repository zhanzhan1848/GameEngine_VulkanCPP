"""Cook a two-room scene with a half-bright emission map or an alpha-masked door."""
import argparse
import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path


def half_texture(path, left, right):
    width, height = 64, 64
    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload +
                struct.pack(">I", zlib.crc32(tag + payload)))
    row = b"\0" + bytes(left) * (width // 2) + bytes(right) * (width // 2)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" +
                     chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)) +
                     chunk(b"IDAT", zlib.compress(row * height)) + chunk(b"IEND", b""))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("kind", choices=("emission", "compact", "mask", "opaque-door"))
    parser.add_argument("--cook", type=Path, required=True)
    args = parser.parse_args()
    out = args.output.resolve()
    cmd = [sys.executable, str(Path(__file__).with_name("two_room.py")), str(out)]
    if args.kind in ("mask", "opaque-door"):
        cmd.append("--closed")
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    path = out / "rooms.gltf"
    asset = json.loads(path.read_text())
    def add_texture(name):
        asset["images"].append({"uri": name})
        asset["textures"].append({"source": len(asset["images"]) - 1})
        return {"index": len(asset["textures"]) - 1}
    if args.kind in ("emission","compact"):
        half_texture(out / "panel_le.png", (0, 0, 0, 255), (255, 255, 255, 255))
        asset["extensionsUsed"] = ["KHR_materials_emissive_strength"]
        panel = next(mat for mat in asset["materials"] if mat["name"] == "red")
        if args.kind == "compact":
            # Replace the large wall by a small physically dimensioned emitter
            # above the floor. The normalized UV map and material are unchanged.
            node = next(n for n in asset["nodes"] if n["name"]=="red_wall")
            node["scale"] = [0.1,0.1,0.1]
            node["translation"] = [-1.35,1.35,1.71]
        panel.update(emissiveFactor=[1, 0.5, 0.25], emissiveTexture=add_texture("panel_le.png"),
                     doubleSided=True, extensions={"KHR_materials_emissive_strength": {"emissiveStrength": 2}})
    else:
        half_texture(out / "door_diffuse.png", (255, 255, 255, 0), (255, 255, 255, 255))
        material = {"name": "cutout-door", "alphaMode": "MASK" if args.kind == "mask" else "OPAQUE",
                    "alphaCutoff": 0.5, "doubleSided": True,
                    "pbrMetallicRoughness": {"baseColorTexture": add_texture("door_diffuse.png"),
                                             "metallicFactor": 0, "roughnessFactor": 1}}
        asset["materials"].append(material)
        door = next(mesh for mesh in asset["meshes"] if mesh["name"] == "door")
        door["primitives"][0]["material"] = len(asset["materials"]) - 1
    path.write_text(json.dumps(asset))
    subprocess.run([args.cook.resolve(), "--pipeline", "rooms.gltf", "rooms.model",
                    "--no-lod", "--no-remesh", "--gi-data"], cwd=out, check=True)


if __name__ == "__main__":
    main()
