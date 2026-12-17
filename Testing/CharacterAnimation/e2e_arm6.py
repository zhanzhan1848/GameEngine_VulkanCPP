#!/usr/bin/env python3
"""character-animation T2.4 场景二：6 轴工业机械臂 IK 链 headless E2E。

机械臂模板（B02：刚体层级复用与蒙皮同一套 Sequence/IK 轨）：
  * 6 关节骨架（PRIMALSKEL1 手写 blob；段长 0.5，总臂展 3.0）
  * 每关节一个实体（机械臂模板装配约定）+ animbind 关节→实体
  * arm6.prig.json（fabrik 7 关节链 base+j1..j6？——链 = base,j1..j6 共 7 关节
    6 段骨；本夹具骨架 = base+j1..j6）
  * seqik 驱动 tip 到内部可达目标 (1.0, 1.0, 0)（|t|≈1.414 < 3）
  * oracle：tip 世界位置 ≈ 目标（FABRIK 内部可达，门禁 ≤1e-4）

用法：python3 e2e_arm6.py --player <PrimalPlayer 路径> [--steps 61]
"""
import argparse
import math
import os
import re
import struct
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")

SEG = 0.5          # 段长（米）
JOINTS = 7         # base + j1..j6（6 段骨）
TARGET = (1.0, 1.0, 0.0)


def wr_u32(v, x):
    v += struct.pack("<I", x)


def wr_f32(v, x):
    v += struct.pack("<f", x)


def wr_u16(v, x):
    v += struct.pack("<H", x)


def wr_name(v, s):
    v += s.encode() + b"\x00"
    while len(v) % 4:
        v.append(0) if isinstance(v, bytearray) else v.extend([0])


def build_skeleton_blob(joint_count: int, seg: float) -> bytes:
    out = bytearray()
    wr_u32(out, 0x314C4B53)          # PRIMALSKEL1
    wr_u32(out, 1)
    wr_u32(out, joint_count)
    names = bytearray()
    offs = []
    joint_names = ["joint_base"] + [f"joint_j{i}" for i in range(1, joint_count)]
    for n in joint_names:
        offs.append(len(names))
        names.extend(n.encode() + b"\x00")
    while len(names) % 4:
        names.append(0)
    mesh_off = len(names)
    names.extend(b"arm\x00")
    while len(names) % 4:
        names.append(0)
    wr_u32(out, len(names))
    out.extend(names)

    # joint records（112 B：name_off4 parent4 T12 quat16 scale12 IBM64）
    def joint_record(name_off, parent, tx, ty, tz):
        wr_u32(out, name_off)
        wr_u32(out, parent)
        wr_f32(out, tx); wr_f32(out, ty); wr_f32(out, tz)
        wr_f32(out, 0); wr_f32(out, 0); wr_f32(out, 0); wr_f32(out, 1)
        wr_f32(out, 1); wr_f32(out, 1); wr_f32(out, 1)
        ibm = [0.0] * 16
        ibm[0] = ibm[5] = ibm[10] = ibm[15] = 1.0
        ibm[12], ibm[13], ibm[14] = -tx, -ty, -tz
        for c in ibm:
            wr_f32(out, c)

    assert struct.calcsize("<IIfff4f3f16f") == 112
    for j in range(joint_count):
        parent = 0xFFFFFFFF if j == 0 else j - 1
        tx = 0.0 if j == 0 else seg
        joint_record(offs[j], parent, tx, 0.0, 0.0)

    wr_u32(out, 1)                    # skins
    wr_u32(out, mesh_off)
    vertex_count = 12
    wr_u32(out, vertex_count)
    for v in range(vertex_count):
        wr_u16(out, 0); wr_u16(out, 1); wr_u16(out, 0); wr_u16(out, 0)
        wr_f32(out, 1.0); wr_f32(out, 0.0); wr_f32(out, 0.0); wr_f32(out, 0.0)
    return bytes(out)


def build_prig() -> str:
    joints = ["joint_base"] + [f"joint_j{i}" for i in range(1, JOINTS)]
    chain = ",".join(f'"{j}"' for j in joints)
    return ('{\n  "schemaVersion": 1,\n  "skeleton": "arm6.skel",\n'
            '  "semanticJoints": { "tip": "joint_j6" },\n'
            '  "ikChains": [\n    { "name": "arm", "solver": "fabrik",\n'
            f'      "joints": [{chain}] }}\n  ]\n}}\n')


def build_scene(work: str, skel: str, prig: str) -> str:
    scene = os.path.join(work, "arm6.primalrun")
    entities = [f'entity\nname "arm_root"\npos 0 0 0\n'
                f'animation "{skel}" "{os.path.join(FIXTURES, "bar.anims")}" 0 0 1\nend\n']
    for i in range(1, JOINTS):
        entities.append(f'entity\nname "arm_j{i}"\npos 0 0 0\nend\n')
    # j6（tip）绑定放最前——Player 的 e2e trace 目标 = 首个绑定实体
    #（根关节恒在原点，trace 首绑会得到恒 0；T2.2c e2e 同款教训）
    binds = [f'animbind "arm_root" "joint_j6" "arm_j6"\n']
    binds.append(f'animbind "arm_root" "joint_base" "arm_root"\n')
    for i in range(1, JOINTS):
        binds.append(f'animbind "arm_root" "joint_j{i}" "arm_j{i}"\n')
    rows = ('# primal-runtime-scene v2\nscene "Arm6"\n' + "".join(entities)
            + "".join(binds)
            + f'animrig "arm_root" "{prig}"\n'
            + 'seqmeta 60 61\n'
            + 'seqik "arm_root" "arm" 2\n'
            + f'seqikkey 0 {TARGET[0]} {TARGET[1]} {TARGET[2]} 0 0 0 0 1 0 1 1\n'
            + f'seqikkey 60 {TARGET[0]} {TARGET[1]} {TARGET[2]} 0 0 0 0 1 0 1 1\n')
    with open(scene, "w") as f:
        f.write(rows)
    return scene


def run_player(player: str, scene: str, work: str, steps: int, tag: str):
    log = os.path.join(work, f"player_{tag}.log")
    with open(log, "w") as f:
        proc = subprocess.run(
            [player, "--headless", "--scene", scene, "--logic-steps", str(steps)],
            stdout=f, stderr=subprocess.STDOUT, text=True, timeout=300)
    if proc.returncode != 0:
        print(f"FAIL: player {tag} exit {proc.returncode}")
        print(open(log).read()[-2000:])
        return None
    positions = {}
    for m in re.finditer(r"seq f=(\d+).*?\nseq fk pos=([-\d.e+]+),([-\d.e+]+),([-\d.e+]+)",
                         open(log).read()):
        positions[int(m.group(1))] = tuple(float(m.group(i)) for i in (2, 3, 4))
    return positions, open(log).read()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", required=True)
    ap.add_argument("--steps", type=int, default=61)
    args = ap.parse_args()

    if not os.path.exists(args.player):
        print(f"FAIL: player not found: {args.player}")
        return 1

    work = tempfile.mkdtemp(prefix="arm6_e2e_")
    skel = os.path.join(work, "arm6.skel")
    with open(skel, "wb") as f:
        f.write(build_skeleton_blob(JOINTS, SEG))
    prig = os.path.join(work, "arm6.prig.json")
    with open(prig, "w") as f:
        f.write(build_prig())
    scene = build_scene(work, skel, prig)
    print(f"scene: {scene}")

    results = []
    logs = []
    for tag in ("run1", "run2"):
        out = run_player(args.player, scene, work, args.steps, tag)
        if out is None:
            return 1
        results.append(out[0])
        logs.append(out[1])
        print(f"{tag}: exit 0, {len(out[0])} fk samples")

    seq_lines = ["".join(l + "\n" for l in log.splitlines() if "seq " in l) for log in logs]
    if seq_lines[0] != seq_lines[1]:
        print("FAIL: seq lines differ across runs (determinism gate)")
        return 1
    print("determinism: seq lines bit-identical across runs")

    if not results[0]:
        print("FAIL: no seq fk pos samples printed")
        return 1

    max_err = 0.0
    for frame, pos in sorted(results[0].items()):
        err = max(abs(pos[0] - TARGET[0]), abs(pos[1] - TARGET[1]), abs(pos[2] - TARGET[2]))
        max_err = max(max_err, err)
        print(f"  f={frame:3d} tip=({pos[0]:+.6f},{pos[1]:+.6f},{pos[2]:+.6f}) "
              f"oracle=({TARGET[0]:+.6f},{TARGET[1]:+.6f},{TARGET[2]:+.6f}) err={err:.3e}")
        if err > 1e-4:
            print(f"FAIL: frame {frame} exceeds 1e-4 gate")
            return 1

    print(f"PASS: max_err={max_err:.3e} (gate 1e-4), determinism bit-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
