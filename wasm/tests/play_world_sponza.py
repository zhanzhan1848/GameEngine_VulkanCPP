"""Optional local geometry test. Run with the path to the play_world executable."""

from pathlib import Path
import struct
import subprocess
import sys

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "scripts"))
from prepare_default_play import read_sponza

groups, _, _ = read_sponza(root / "EngineTest/assets/SponzaTangentFrames.model")
with subprocess.Popen([sys.argv[1], "--sponza"], stdin=subprocess.PIPE) as test:
    for (_, diffuse, _), meshes in groups:
        if diffuse.lower().startswith(("sponza_curtain_", "sponza_fabric_")):
            continue
        for data, meta in meshes:
            offset = 4 + len(meta["name"].encode("utf-8"))
            _, _, stride, _, vertices, width, indices, _ = struct.unpack_from("<7If", data, offset)
            positions = offset + 32
            start = positions + vertices * (12 + stride)
            test.stdin.write(struct.pack("<III", vertices, indices, width))
            test.stdin.write(data[positions:positions + vertices * 12])
            test.stdin.write(data[start:start + indices * width])
sys.exit(test.returncode)
