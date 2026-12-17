#!/usr/bin/env python3
# character-animation S1 headless E2E（CPU-only，任何平台可跑）。
#
# 链路：程序化生成 2 关节规范夹具 .glb → ContentTools CookCharacter 四件套 →
# 手写 .primalrun（mesh + animation 行）→ PrimalPlayer --headless 播放 N 步 +
# --animation-trace → 与解析 oracle 对比（≤1e-5 m）+ 双跑逐位一致。
#
# 用法：python3 e2e_headless.py --player <PrimalPlayer 路径> [--contenttools <dylib 路径>]
# 退出码 0 = 全部通过。
import argparse
import ctypes
import math
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile

K_PI = 3.14159265358979323846
VERTICES = [
    ((0.0, -0.1, 0.0), (1.0, 0.0)),
    ((0.0,  0.1, 0.0), (1.0, 0.0)),
    ((1.0, -0.1, 0.0), (0.5, 0.5)),
    ((1.0,  0.1, 0.0), (0.5, 0.5)),
    ((2.0, -0.1, 0.0), (0.0, 1.0)),
    ((2.0,  0.1, 0.0), (0.0, 1.0)),
]
INDICES = [0, 1, 2, 1, 3, 2, 2, 3, 4, 3, 5, 4]
JOINTS_0 = {0: (0, 0, 0, 0), 1: (0, 0, 0, 0), 2: (0, 1, 0, 0),
            3: (0, 1, 0, 0), 4: (1, 0, 0, 0), 5: (1, 0, 0, 0)}


def append_u32(v, x):
    v += struct.pack("<I", x)


def append_aligned(v, data):
    v += data
    while len(v) % 4:
        v.append(0)


def build_glb():
    bin_data = bytearray()
    for pos, _ in VERTICES:
        append_aligned(bin_data, struct.pack("<3f", *pos))
    for _ in VERTICES:
        append_aligned(bin_data, struct.pack("<3f", 0.0, 0.0, 1.0))
    for vi in range(6):
        append_aligned(bin_data, struct.pack("<4H", *JOINTS_0[vi]))
    for _, w in VERTICES:
        append_aligned(bin_data, struct.pack("<4f", w[0], w[1], 0.0, 0.0))
    append_aligned(bin_data, struct.pack("<12H", *INDICES))
    # inverse bind：root=I；tip=T(-1,0,0)（列主序）
    ibm_root = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    ibm_tip = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -1, 0, 0, 1]
    append_aligned(bin_data, struct.pack("<16f", *ibm_root))
    append_aligned(bin_data, struct.pack("<16f", *ibm_tip))
    append_aligned(bin_data, struct.pack("<3f", 0.0, 1.0, 2.0))
    s45 = math.sin(K_PI / 4.0)
    c45 = math.cos(K_PI / 4.0)
    quats = []
    for q in [(0, 0, 0, 1), (0, 0, s45, c45), (0, 0, 0, 1),
              (0, 0, 0, 1), (0, 0, -s45, c45), (0, 0, 0, 1)]:
        quats += [struct.pack("<4f", *q)]
    append_aligned(bin_data, b"".join(quats))

    json_text = (
        '{"asset":{"version":"2.0"},"scene":0,"scenes":[{"nodes":[0,1,2]}],'
        '"nodes":[{"name":"joint_root","children":[1]},'
        '{"name":"joint_tip","translation":[1.0,0.0,0.0]},'
        '{"name":"bar","mesh":0,"skin":0}],'
        '"skins":[{"joints":[0,1],"inverseBindMatrices":4}],'
        '"meshes":[{"name":"bar","primitives":[{"attributes":'
        '{"POSITION":0,"NORMAL":1,"JOINTS_0":2,"WEIGHTS_0":3},'
        '"indices":5,"mode":4}]}],'
        '"animations":[{"name":"flap","samplers":['
        '{"input":6,"output":7,"interpolation":"LINEAR"},'
        '{"input":6,"output":8,"interpolation":"LINEAR"}],'
        '"channels":[{"sampler":0,"target":{"node":0,"path":"rotation"}},'
        '{"sampler":1,"target":{"node":1,"path":"rotation"}}]}],'
        f'"buffers":[{{"byteLength": {len(bin_data)}}}],'
        '"bufferViews":['
        '{"buffer":0,"byteOffset":0,"byteLength":72},'
        '{"buffer":0,"byteOffset":72,"byteLength":72},'
        '{"buffer":0,"byteOffset":144,"byteLength":48},'
        '{"buffer":0,"byteOffset":192,"byteLength":96},'
        '{"buffer":0,"byteOffset":288,"byteLength":24},'
        '{"buffer":0,"byteOffset":312,"byteLength":128},'
        '{"buffer":0,"byteOffset":440,"byteLength":12},'
        '{"buffer":0,"byteOffset":452,"byteLength":48},'
        '{"buffer":0,"byteOffset":500,"byteLength":48}],'
        '"accessors":['
        '{"bufferView":0,"componentType":5126,"count":6,"type":"VEC3"},'
        '{"bufferView":1,"componentType":5126,"count":6,"type":"VEC3"},'
        '{"bufferView":2,"componentType":5123,"count":6,"type":"VEC4"},'
        '{"bufferView":3,"componentType":5126,"count":6,"type":"VEC4"},'
        '{"bufferView":5,"componentType":5126,"count":2,"type":"MAT4"},'
        '{"bufferView":4,"componentType":5123,"count":12,"type":"SCALAR"},'
        '{"bufferView":6,"componentType":5126,"count":3,"type":"SCALAR"},'
        '{"bufferView":7,"componentType":5126,"count":3,"type":"VEC4"},'
        '{"bufferView":8,"componentType":5126,"count":3,"type":"VEC4"}]}')

    out = bytearray()
    append_u32(out, 0x46546C67)
    append_u32(out, 2)
    json_padded = (len(json_text) + 3) & ~3
    append_u32(out, 12 + 8 + json_padded + 8 + len(bin_data))
    append_u32(out, len(json_text))
    append_u32(out, 0x4E4F534A)
    append_aligned(out, json_text.encode())
    append_u32(out, len(bin_data))
    append_u32(out, 0x004E4942)
    out += bin_data
    return bytes(out)


def load_contenttools(explicit_path):
    """加载 ContentTools dylib（Mac 上修 @executable_path → @loader_path）。"""
    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates += [
        os.path.join(repo, "Darwin", "Debug", "libContentTools.dylib"),
        os.path.join(repo, "Darwin", "Debug", "libContentTools.so"),
        os.path.join(repo, "Darwin", "Debug", "ContentTools.dll"),
    ]
    lib_path = next((c for c in candidates if os.path.exists(c)), None)
    if lib_path is None:
        raise SystemExit(f"ContentTools library not found (tried {candidates})")

    if platform.system() == "Darwin":
        workdir = tempfile.mkdtemp(prefix="anim_e2e_lib")
        shutil.copy(lib_path, workdir)
        fbx_candidates = [
            os.path.join(repo, "third_party", "FBX_SDK", "Mac", "lib", "release", "libfbxsdk.dylib"),
            os.path.join(repo, "third_party", "FBX_SDK", "Mac", "lib", "debug", "libfbxsdk.dylib"),
        ]
        fbx = next((c for c in fbx_candidates if os.path.exists(c)), None)
        if fbx:
            shutil.copy(fbx, workdir)
            subprocess.run(["install_name_tool", "-change",
                            "@executable_path/libfbxsdk.dylib",
                            "@loader_path/libfbxsdk.dylib",
                            os.path.join(workdir, os.path.basename(lib_path))],
                           check=False)
        lib_path = os.path.join(workdir, os.path.basename(lib_path))
    return ctypes.CDLL(lib_path)


def h2f(h):
    return struct.unpack("<f", struct.pack("<I", int(h, 16)))[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", required=True, help="PrimalPlayer 可执行路径")
    ap.add_argument("--contenttools", default=None, help="ContentTools 库路径（可选）")
    ap.add_argument("--fixtures", default=None,
                    help="预 cook 夹具目录（bar.mesh/.skel/.anims；无 ContentTools 的环境用，"
                         "如 GitHub hosted macos 无 FBX SDK）")
    ap.add_argument("--steps", type=int, default=150)
    args = ap.parse_args()

    work = tempfile.mkdtemp(prefix="anim_e2e_")
    content_dir = os.path.join(work, "Content")
    os.makedirs(content_dir, exist_ok=True)

    glb = os.path.join(work, "bar.glb")
    with open(glb, "wb") as f:
        f.write(build_glb())

    prefix = os.path.join(content_dir, "bar")
    if args.fixtures:
        # 预 cook 夹具模式（hosted CI 无 FBX SDK，无法本地 cook）：直接复用
        # 提交的确定性产物（本地由 CookCharacter 生成后提交）。
        copied = 0
        for ext in (".mesh", ".skel", ".anims"):
            src = os.path.join(args.fixtures, "bar" + ext)
            if not os.path.exists(src):
                print(f"FAIL: fixture missing: {src}")
                return 1
            shutil.copy(src, prefix + ext)
            copied += 1
        print(f"fixtures mode: copied {copied} pre-cooked artifacts")
    else:
        lib = load_contenttools(args.contenttools)
        lib.CookCharacter.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        lib.CookCharacter.restype = ctypes.c_uint32
        rc = lib.CookCharacter(glb.encode(), prefix.encode())
        if rc != 1:
            report = os.path.join(prefix + ".skel.report.json")
            print(f"FAIL: CookCharacter returned {rc}", flush=True)
            if os.path.exists(report):
                print(open(report).read())
            return 1

    scene = os.path.join(work, "anim.primalrun")
    with open(scene, "w") as f:
        f.write('# primal-runtime-scene v2\nscene "AnimBar"\nentity\nname "Bar"\n'
                'pos 0 0 0\nmesh "Content/bar.mesh"\n'
                'animation Content/bar.skel Content/bar.anims 0 1 1\nend\n')

    traces = []
    for run in (1, 2):
        trace = os.path.join(work, f"trace_run{run}.csv")
        proc = subprocess.run(
            [args.player, "--headless", "--scene", scene,
             "--logic-steps", str(args.steps), "--animation-trace", trace],
            capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            print(f"FAIL: player run{run} exit {proc.returncode}\n{proc.stderr[-2000:]}")
            return 1
        traces.append(trace)
        print(f"run{run}: exit 0")

    # 双跑逐位一致
    a, b = open(traces[0], "rb").read(), open(traces[1], "rb").read()
    if a != b:
        print("FAIL: traces differ across runs (determinism gate)")
        return 1
    print("determinism: bit-identical across runs")

    # oracle 对比：j1（tip）平移 = (cos a − 1, sin a, 0)，a = flap(phase)，
    # phase = fmod(raw, 2)（引擎 wrap 语义）
    rows = open(traces[0]).read().strip().split("\n")[1:]
    if len(rows) != args.steps:
        print(f"FAIL: expected {args.steps} rows, got {len(rows)}")
        return 1
    max_err = 0.0
    for line in rows:
        parts = line.split(",")
        phase_raw = h2f(parts[1])
        phase = math.fmod(phase_raw, 2.0) if phase_raw >= 2.0 else phase_raw
        a_deg = 90.0 * phase if phase <= 1.0 else 90.0 * (2.0 - phase)
        ar = math.radians(a_deg)
        ex, ey = math.cos(ar) - 1.0, math.sin(ar)
        gx, gy = h2f(parts[5]), h2f(parts[6])
        max_err = max(max_err, abs(gx - ex), abs(gy - ey))
    print(f"oracle: rows={len(rows)} max_err={max_err:.3e} (gate <=1e-5)")
    if max_err > 1e-5:
        return 1

    print("character-animation S1 headless E2E: PASS")
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
