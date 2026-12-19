"""Feed real Sponza meshes to a native play_world or a Node play_world.js."""

from pathlib import Path
import struct
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "scripts"))
from prepare_default_play import read_sponza

groups, _, _ = read_sponza(root / "EngineTest/assets/SponzaTangentFrames.model")
command = [sys.argv[1], "--sponza"]
if sys.argv[1].endswith(".js"):
    command.insert(0, "node")
with subprocess.Popen(command, stdin=subprocess.PIPE) as test:
    for (_, diffuse, _), meshes in groups:
        cloth = diffuse.lower().startswith(("sponza_curtain_", "sponza_fabric_"))
        for data, meta in meshes:
            offset = 4 + len(meta["name"].encode("utf-8"))
            _, _, stride, _, vertices, width, indices, _ = struct.unpack_from("<7If", data, offset)
            positions = offset + 32
            start = positions + vertices * (12 + stride)
            material = diffuse.encode("utf-8")
            test.stdin.write(struct.pack("<IIIII", vertices, indices, width, stride if cloth else 0, len(material)))
            test.stdin.write(material)
            test.stdin.write(data[positions:positions + vertices * 12])
            if cloth:
                test.stdin.write(data[positions + vertices * 12:start])
            test.stdin.write(data[start:start + indices * width])
sys.exit(test.returncode)
