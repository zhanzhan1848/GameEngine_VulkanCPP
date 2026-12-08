#!/usr/bin/env python3
"""character-animation T2.2 E2E：Sequence FK 轨 → PrimalPlayer 复现（A03 Player 侧）。

手写 .primalrun（animbind + seqfk/seqfkkey 顶层行）→ PrimalPlayer --headless
逐帧应用 FK 姿态写回（关节全局 → 绑定实体世界 TRS）→ 解析打印的
`seq fk pos=...` 与独立 oracle 对账（≤1e-4 门禁，同 S1 口径）+ 双跑逐位一致。

场景契约：arm_root 挂 AnimationPlayer（bar 夹具 2 关节骨架）；joint_root
被 seqfk 驱动 0→90°（rot-only：平移保持 bind）；joint_tip 绑定 arm_mid 实体。
oracle：j1 全局 = Rz(a)·T(1,0,0) = (cos a, sin a, 0)，a = 90°·f/60。

用法：python3 e2e_sequence.py --player <PrimalPlayer 路径> [--steps 61]
"""
import argparse
import math
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures")


def build_scene(work: str, ik: bool) -> str:
    scene = os.path.join(work, "seq.primalrun")
    prig = os.path.join(FIXTURES, "bar.prig.json")
    rows = (
        '# primal-runtime-scene v2\nscene "SeqArm"\n'
        f'entity\nname "arm_root"\npos 0 0 0\n'
        f'animation "{os.path.join(FIXTURES, "bar.skel")}" '
        f'"{os.path.join(FIXTURES, "bar.anims")}" 0 1 0\nend\n'
        f'entity\nname "arm_mid"\npos 0 0 0\nend\n'
        'animbind "arm_root" "joint_tip" "arm_mid"\n'
        'seqmeta 60 61\n'
    )
    if ik:
        # IK 场景：animrig 挂 RigProfile，seqik 驱动 arm 链（fabrik 2 关节=
        # 单段）。单段链 base 钉死、骨长恒 1——目标取恰在可达圆上的
        # (0.6,0.8,0)（内部目标物理不可达，属引擎 3 关节单测覆盖面）。
        rows += (
            f'animrig "arm_root" "{prig}"\n'
            'seqik "arm_root" "arm" 2\n'
            'seqikkey 0 0.6 0.8 0 0 0 0 0 1 0 1 1\n'
            'seqikkey 60 0.6 0.8 0 0 0 0 0 1 0 1 1\n')
    else:
        # FK 场景：joint_root rot-only 0→90°，j1 全局 = Rz(a)·T(1,0,0)
        rows += (
            'seqfk "arm_root" "joint_root" 2\n'
            'seqfkkey 0 0 0 0 0 0 0 0 0\n'
            'seqfkkey 60 0 0 90 0 0 0 0 0\n')
    with open(scene, "w") as f:
        f.write(rows)
    return scene


def oracle(frame: int, ik: bool):
    if ik:
        return (0.6, 0.8, 0.0)   # 可达圆上目标：tip 全局 ≈ 目标（契约 ≤1e-4）
    a = math.radians(90.0 * frame / 60.0)
    return (math.cos(a), math.sin(a), 0.0)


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
    ap.add_argument("--ik", action="store_true", help="IK 轨场景（默认 FK 轨）")
    args = ap.parse_args()

    if not os.path.exists(args.player):
        print(f"FAIL: player not found: {args.player}")
        return 1

    work = tempfile.mkdtemp(prefix="seq_e2e_")
    scene = build_scene(work, args.ik)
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

    # 逐位一致（双跑 stdout 的 seq 行）
    seq_lines = ["".join(l + "\n" for l in log.splitlines() if "seq " in l) for log in logs]
    if seq_lines[0] != seq_lines[1]:
        print("FAIL: seq lines differ across runs (determinism gate)")
        print("run1:", seq_lines[0][:600])
        print("run2:", seq_lines[1][:600])
        return 1
    print("determinism: seq lines bit-identical across runs")

    if not results[0]:
        print("FAIL: no seq fk pos samples printed")
        return 1

    max_err = 0.0
    for frame, pos in sorted(results[0].items()):
        ex, ey, ez = oracle(frame, args.ik)
        err = max(abs(pos[0] - ex), abs(pos[1] - ey), abs(pos[2] - ez))
        max_err = max(max_err, err)
        print(f"  f={frame:3d} pos=({pos[0]:+.6f},{pos[1]:+.6f},{pos[2]:+.6f}) "
              f"oracle=({ex:+.6f},{ey:+.6f},{ez:+.6f}) err={err:.3e}")
        if err > 1e-4:
            print(f"FAIL: frame {frame} exceeds 1e-4 gate")
            return 1

    print(f"PASS: max_err={max_err:.3e} (gate 1e-4), determinism bit-identical")
    return 0


if __name__ == "__main__":
    sys.exit(main())
