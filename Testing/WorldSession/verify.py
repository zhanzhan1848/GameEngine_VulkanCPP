"""Run against an actual Player, keeping the exported content and all slots in a temporary directory."""
import argparse
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("player", type=Path)
parser.add_argument("--window", action="store_true")
args = parser.parse_args()
player = args.player.resolve()
source = Path(__file__).resolve().parent

def inspect_slot(path):
    data = path.read_bytes()
    assert data[:8] == b"PRIMALS1"
    pos = 8
    def integer():
        nonlocal pos
        value, = struct.unpack_from("<Q", data, pos)
        pos += 8
        return value
    def blob():
        nonlocal pos
        length = integer()
        pos += length
        return data[pos-length:pos]
    project, active, step = blob(), blob(), integer()
    scenes = {}
    for _ in range(integer()):
        scene, local, sequence = blob(), integer(), integer()
        native, instances = blob(), blob()
        assert native
        poses = {}
        for _ in range(integer()):
            entity = blob()
            poses[entity] = tuple(struct.unpack("<f", struct.pack("<I", integer()))[0] for _ in range(9))
        scenes[scene] = (local, poses, instances)
    assert pos + 8 == len(data)
    return active, step, scenes

with tempfile.TemporaryDirectory(prefix="primal-world-") as tmp:
    base = Path(tmp)
    content = base / "portable"
    content.mkdir()
    for file in source.iterdir():
        if file.suffix in {".primalworld", ".primalrun", ".lua"}:
            shutil.copy(file, content)
    def run(steps, slot_dir, load=None, success=True):
        cmd = [str(player), "--world", str(content/"project.primalworld"), "--save-dir", str(slot_dir)]
        cmd += ["--dryrun", str(steps), "--mode", "0", "--width", "160", "--height", "90"] if args.window else ["--headless", "--logic-steps", str(steps)]
        if load: cmd += ["--load-slot", load]
        proc = subprocess.run(cmd, cwd=base, capture_output=True, timeout=90)
        log = (proc.stdout + proc.stderr).decode(errors="replace")
        if (proc.returncode == 0) != success or "assertion failed" in log:
            raise AssertionError(f"{cmd} exited {proc.returncode}\n{log[-7000:]}")
        return log

    reference = base / "continuous"
    run(15, reference)
    active, step, scenes = inspect_slot(reference/"final.sav")
    assert (active, step) == (b"courtyard", 15)
    assert scenes[b"hall"][0] == 6 and scenes[b"hall"][1][b"door"][:3] == (0, 3, -2)
    local, poses, instances = scenes[b"courtyard"]
    assert local == 9 and len(poses) == 3 and b"courtyard:1/guard-body" not in poses
    assert poses[b"courtyard:2/guard-body"][:3] == (2, 0, 8)
    assert poses[b"courtyard:2/badge"][:3] == (0, 1, 0)
    for slot, remaining in [("pending", 14), ("patrol", 7), ("returned", 3)]:
        restored = base / slot
        restored.mkdir()
        shutil.copy(reference/(slot+".sav"), restored)
        run(remaining, restored, slot)
        assert (restored/"final.sav").read_bytes() == (reference/"final.sav").read_bytes(), slot
    bad = (reference/"patrol.sav").read_bytes()
    for corrupt in [bad[:-4], bad[:40]+bytes([bad[40]^1])+bad[41:]]:
        (reference/"damaged.sav").write_bytes(corrupt)
        assert "corrupt" in run(1,reference,"damaged",False)
    print("Passed world round trips, local transforms, two independent Prefabs, deletion, pending event, three cross-process continuations and damaged slots.")
