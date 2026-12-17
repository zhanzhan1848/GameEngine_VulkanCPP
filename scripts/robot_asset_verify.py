#!/usr/bin/env python3
# 机器人资产管线离线验证段：GLB → ContentTools CookCharacter → 断言报告。
#
# 验证一张（可能是 Blender 分区导出的）rigged GLB 仍满足引擎骨骼化 cook
# 契约：ok=true、关节数达标、蒙皮顶点>0、动画段存在。产物五件套
# （.mesh/.skel/.anims/.skel.report.json/.model.json）落 --workdir（默认临时目录）。
#
# 用法：
#   python3 scripts/robot_asset_verify.py --glb /tmp/robot_zoned.glb \
#       [--contenttools <dylib>] [--min-joints 16] [--workdir DIR]
# 退出码 0=通过；1=契约失败；2=参数/环境失败。
import argparse
import ctypes
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile


def load_contenttools(explicit_path):
    """加载 ContentTools dylib（Mac 上修 @executable_path → @loader_path）。
    模式与 Testing/CharacterAnimation/e2e_headless.py::load_contenttools 一致。"""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if explicit_path:
        candidates = [os.path.abspath(explicit_path)]
    else:
        candidates = [
            os.path.join(repo, "Darwin", "Debug", "libContentTools.dylib"),
            os.path.join(repo, "Darwin", "DebugVulkan", "artifacts", "Debug", "libContentTools.dylib"),
            os.path.join(repo, "Darwin", "MetalParity", "artifacts", "Debug", "libContentTools.dylib"),
            os.path.join(repo, "Darwin", "Debug", "libContentTools.so"),
            os.path.join(repo, "Darwin", "Debug", "ContentTools.dll"),
        ]
    existing = [c for c in candidates if os.path.exists(c)]
    if not existing:
        raise SystemExit(f"ContentTools library not found (tried {candidates})")
    # 多树布局下取最新的（Debug 树历史上 BUILD_CONTENT_TOOLS=OFF，其 dylib
    # 可能是旧配置残留；2026-12-09 报告修复后必须用新编的）。
    lib_path = max(existing, key=os.path.getmtime)

    if platform.system() == "Darwin":
        workdir = tempfile.mkdtemp(prefix="robot_asset_lib")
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


def main():
    ap = argparse.ArgumentParser(description="CookCharacter 契约验证（AI 资产管线 verify 段）")
    ap.add_argument("--glb", required=True, help="待验证的 rigged GLB 路径")
    ap.add_argument("--contenttools", default=None, help="ContentTools 库路径（可选）")
    ap.add_argument("--min-joints", type=int, default=16, help="最小关节数（默认 16=人形下限）")
    ap.add_argument("--min-clips", type=int, default=1, help="最小动画段数（默认 1）")
    ap.add_argument("--require-textures", action="store_true",
                    help="核对主材质的底色、法线和 ORM 能从源资产目录定位")
    ap.add_argument("--workdir", default=None, help="产物输出目录（默认临时目录）")
    args = ap.parse_args()

    if not os.path.exists(args.glb):
        print(f"FAIL: GLB not found: {args.glb}")
        return 2

    workdir = args.workdir or tempfile.mkdtemp(prefix="robot_asset_verify_")
    os.makedirs(workdir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.glb))[0]
    prefix = os.path.join(workdir, stem)

    lib = load_contenttools(args.contenttools)
    lib.CookCharacter.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    lib.CookCharacter.restype = ctypes.c_uint32
    rc = lib.CookCharacter(args.glb.encode(), prefix.encode())
    report_path = prefix + ".skel.report.json"

    if rc != 1 or not os.path.exists(report_path):
        print(f"FAIL: CookCharacter rc={rc}, report={'missing' if not os.path.exists(report_path) else 'present'}")
        if os.path.exists(report_path):
            print(open(report_path, encoding="utf-8").read())
        return 1

    with open(report_path, encoding="utf-8") as f:
        report = json.load(f)

    if not report.get("ok"):
        print(f"FAIL: skeletal cook failed: {report}")
        return 1
    joints = int(report.get("joints", 0))
    skin_verts = int(report.get("skinVertices", 0))
    clips = int(report.get("clips", 0))
    problems = []
    if joints < args.min_joints:
        problems.append(f"joints={joints} < min {args.min_joints}")
    if skin_verts <= 0:
        problems.append("skinVertices=0")
    if clips < args.min_clips:
        problems.append(f"clips={clips} < min {args.min_clips}")
    if args.require_textures:
        with open(prefix + ".model.json", encoding="utf-8") as f:
            materials = json.load(f)["materials"]
        for slot in ("diffuse", "normal", "orm"):
            reference = materials[0].get(slot) if materials else None
            if (not reference or os.path.isabs(reference)
                    or not os.path.isfile(os.path.join(os.path.dirname(args.glb), reference))):
                problems.append(f"{slot} texture is missing or is not source-relative: {reference!r}")

    print(f"report: joints={joints}, skinVertices={skin_verts}, clips={clips}, "
          f"meshBytes={report.get('meshBytes')}, skelBytes={report.get('skelBytes')}, "
          f"animsBytes={report.get('animsBytes')}")
    if problems:
        print("FAIL: " + "; ".join(problems))
        return 1

    produced = [p for p in (prefix + ext for ext in
                            (".mesh", ".model.json", ".skel", ".anims", ".skel.report.json"))
                if os.path.exists(p)]
    print(f"PASS: skeletal cook contract ok; artifacts in {workdir}:")
    for p in produced:
        print(f"  {os.path.basename(p)}  ({os.path.getsize(p)} B)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
