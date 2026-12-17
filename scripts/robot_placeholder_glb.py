#!/usr/bin/env python3
# 机器人占位 rigged GLB 生成器（AI 资产管线的无 key 冒烟夹具）。
#
# 产物 = 最小人形机器人 GLB：16 关节骨架 + 蒙皮（JOINTS_0/WEIGHTS_0）+
# COLOR_0 三区着色（亮银装甲 / 青色发光条 / 深色内衬）+ idle 动画一段。
# 用途：在无 MESHY_API_KEY 时打通 Blender 材质槽分区 → CookCharacter →
# 编辑器导入的全链验证；分区/蒙皮/动画语义与真实 Meshy rigged GLB 对齐。
#
# 用法：python3 scripts/robot_placeholder_glb.py --out /tmp/robot_placeholder.glb
# 结构参考 Testing/CharacterAnimation/e2e_headless.py::build_glb（S1 夹具）。
import argparse
import math
import struct
from pathlib import Path

K_PI = 3.14159265358979323846

# 颜色区（COLOR_0，线性 sRGB 近似）：与 Blender 分区脚本 robot_material_zones.py
# 的 HSV 判据对齐——亮银=装甲槽、青色=发光槽、深色=内衬槽。
SILVER = (0.75, 0.77, 0.80)
CYAN = (0.10, 0.90, 0.95)
DARK = (0.10, 0.11, 0.13)

# 关节表：(名字, 父索引, 父相对平移)。索引即 glTF node/joint 序号。
JOINTS = [
    ("hips",       -1, (0.0, 1.00, 0.0)),
    ("spine",       0, (0.0, 0.10, 0.0)),
    ("chest",       1, (0.0, 0.15, 0.0)),
    ("head",        2, (0.0, 0.20, 0.0)),
    ("arm_l",       2, (0.25, 0.10, 0.0)),
    ("forearm_l",   4, (0.25, 0.00, 0.0)),
    ("hand_l",      5, (0.20, 0.00, 0.0)),
    ("arm_r",       2, (-0.25, 0.10, 0.0)),
    ("forearm_r",   7, (-0.25, 0.00, 0.0)),
    ("hand_r",      8, (-0.20, 0.00, 0.0)),
    ("thigh_l",     0, (0.13, -0.05, 0.0)),
    ("shin_l",     10, (0.0, -0.40, 0.0)),
    ("foot_l",     11, (0.0, -0.40, 0.0)),
    ("thigh_r",     0, (-0.13, -0.05, 0.0)),
    ("shin_r",     13, (0.0, -0.40, 0.0)),
    ("foot_r",     14, (0.0, -0.40, 0.0)),
]

# 段盒体：(关节索引, 中心, 半尺寸, 每面颜色)。前(+Z)面可单独给色——
# 胸甲前面给青色发光条，腿盒整体深色，其余亮银。
BOXES = [
    (0,  (0.00, 1.00, 0.0), (0.16, 0.06, 0.10), SILVER, SILVER),   # pelvis
    (2,  (0.00, 1.25, 0.0), (0.18, 0.21, 0.10), CYAN,   SILVER),   # 胸甲（前面发光条）
    (3,  (0.00, 1.68, 0.0), (0.09, 0.10, 0.09), SILVER, SILVER),   # head
    (4,  (0.36, 1.28, 0.0), (0.06, 0.15, 0.06), SILVER, SILVER),   # upper arm l
    (5,  (0.36, 0.98, 0.0), (0.05, 0.15, 0.05), DARK,   DARK),     # forearm l
    (6,  (0.36, 0.78, 0.0), (0.05, 0.06, 0.03), DARK,   DARK),     # hand l
    (7,  (-0.36, 1.28, 0.0), (0.06, 0.15, 0.06), SILVER, SILVER),  # upper arm r
    (8,  (-0.36, 0.98, 0.0), (0.05, 0.15, 0.05), DARK,  DARK),     # forearm r
    (9,  (-0.36, 0.78, 0.0), (0.05, 0.06, 0.03), DARK,  DARK),     # hand r
    (10, (0.13, 0.82, 0.0), (0.08, 0.20, 0.08), DARK,   DARK),     # thigh l
    (11, (0.13, 0.42, 0.0), (0.07, 0.20, 0.07), DARK,   DARK),     # shin l
    (12, (0.13, 0.05, 0.06), (0.07, 0.05, 0.14), SILVER, DARK),    # foot l
    (13, (-0.13, 0.82, 0.0), (0.08, 0.20, 0.08), DARK,  DARK),     # thigh r
    (14, (-0.13, 0.42, 0.0), (0.07, 0.20, 0.07), DARK,  DARK),     # shin r
    (15, (-0.13, 0.05, 0.06), (0.07, 0.05, 0.14), SILVER, DARK),   # foot r
]


def global_rest(joint_index):
    """关节全局静息平移（全链旋转恒等 → 累积平移即可）。"""
    x = y = z = 0.0
    i = joint_index
    while i != -1:
        _, parent, t = JOINTS[i]
        x, y, z = x + t[0], y + t[1], z + t[2]
        i = parent
    return (x, y, z)


def append_u32(v, x):
    v += struct.pack("<I", x)


def append_aligned(v, data):
    v += data
    while len(v) % 4:
        v.append(0)


def add_box(positions, normals, colors, indices, joint, center, half, front_color, side_color):
    """一个 8 顶点盒体（24 顶点带面法线版太大，这里共享 8 顶点 + 近似法线）。"""
    cx, cy, cz = center
    hx, hy, hz = half
    base = len(positions)
    corners = [(cx - hx, cy - hy, cz - hz), (cx + hx, cy - hy, cz - hz),
               (cx + hx, cy + hy, cz - hz), (cx - hx, cy + hy, cz - hz),
               (cx - hx, cy - hy, cz + hz), (cx + hx, cy - hy, cz + hz),
               (cx + hx, cy + hy, cz + hz), (cx - hx, cy + hy, cz + hz)]
    positions.extend(corners)
    # 面：z- (0,3,2,1) z+ (4,5,6,7) x- (0,4,7,3) x+ (1,2,6,5)
    #     y- (0,1,5,4) y+ (3,7,6,2)——共享顶点法线按盒体半径方向近似。
    for (px, py, pz) in corners:
        n = (px - cx, py - cy, pz - cz)
        norm = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
        normals.append((n[0] / norm, n[1] / norm, n[2] / norm))
    # 顶点色：z+ 面（前面，顶点 4-7）用 front_color，其余 side_color。
    for k in range(8):
        colors.append(front_color if k >= 4 else side_color)
    quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 4, 7, 3),
             (1, 2, 6, 5), (0, 1, 5, 4), (3, 7, 6, 2)]
    for (a, b, c, d) in quads:
        indices.extend([base + a, base + b, base + c,
                        base + a, base + c, base + d])
    # 蒙皮：整盒 1.0 权重绑到所属关节。
    return [(joint, 1.0)] * 8


def build_glb():
    positions, normals, colors, indices, skin = [], [], [], [], []
    for (joint, center, half, fc, sc) in BOXES:
        skin.extend(add_box(positions, normals, colors, indices, joint, center, half, fc, sc))

    n_verts = len(positions)
    bin_data = bytearray()
    sections = []

    def section(data):
        """追加一段 accessor 数据并记账（offset, length）——每段一条 bufferView。"""
        start = len(bin_data)
        bin_data.extend(data)
        while len(bin_data) % 4:
            bin_data.append(0)
        sections.append((start, len(bin_data) - start))

    section(b"".join(struct.pack("<3f", *p) for p in positions))
    section(b"".join(struct.pack("<3f", *n) for n in normals))
    section(b"".join(struct.pack("<3f", *c) for c in colors))
    section(b"".join(struct.pack("<4H", j, 0, 0, 0) for (j, _) in skin))
    section(b"".join(struct.pack("<4f", w, 0.0, 0.0, 0.0) for (_, w) in skin))
    section(struct.pack(f"<{len(indices)}H", *indices))

    # IBM：inverse(global rest)（纯平移的逆 = 负平移，列主序）。
    section(b"".join(
        struct.pack("<16f",
                    1, 0, 0, 0,
                    0, 1, 0, 0,
                    0, 0, 1, 0,
                    -global_rest(ji)[0], -global_rest(ji)[1], -global_rest(ji)[2], 1)
        for ji in range(len(JOINTS))))

    # idle 动画：hips 绕 Z 微摆（3 关键帧：+5° / -5° / +5°；output 与 input
    # 关键帧数必须相等）。单 channel——glTF 规范不允许两个 channel 瞄准
    # 同一 (node,path)。
    s5 = math.sin(K_PI / 18.0)
    c5 = math.cos(K_PI / 18.0)
    section(struct.pack("<3f", 0.0, 1.0, 2.0))
    section(b"".join(struct.pack("<4f", 0.0, 0.0, q, c5)
                     for q in (s5, -s5, s5)))

    # bufferViews / accessors：与 section 顺序一一对应。
    n_pos, n_nrm, n_col = n_verts, n_verts, n_verts
    n_jnt, n_wgt = n_verts, n_verts
    n_idx = len(indices)
    n_joint = len(JOINTS)
    bv, ac = [], []
    # 0:POSITION 1:NORMAL 2:COLOR_0 3:JOINTS_0 4:WEIGHTS_0 5:indices 6:IBM
    # 7:anim time 8:anim rot0
    layout = [
        (n_pos, "VEC3", 5126), (n_nrm, "VEC3", 5126), (n_col, "VEC3", 5126),
        (n_jnt, "VEC4", 5123), (n_wgt, "VEC4", 5126),
        (n_idx, "SCALAR", 5123),
        (n_joint, "MAT4", 5126),
        (3, "SCALAR", 5126), (3, "VEC4", 5126),
    ]
    for i, (count, ctype, comp) in enumerate(layout):
        off, length = sections[i]
        bv.append({"buffer": 0, "byteOffset": off, "byteLength": length})
        acc = {"bufferView": i, "componentType": comp, "count": count, "type": ctype}
        # glTF 规范：POSITION accessor 必须带 min/max（Blender 导入器强依赖）。
        if ctype == "VEC3" and i == 0:
            acc["min"] = [min(p[k] for p in positions) for k in range(3)]
            acc["max"] = [max(p[k] for p in positions) for k in range(3)]
        ac.append(acc)

    children = {}
    for i, (_, parent, _) in enumerate(JOINTS):
        children.setdefault(parent, []).append(i)
    nodes = []
    for i, (name, parent, t) in enumerate(JOINTS):
        node = {"name": name, "translation": list(t)}
        if i in children:
            node["children"] = children[i]
        nodes.append(node)
    mesh_node_index = n_joint
    nodes.append({"name": "robot_body", "mesh": 0, "skin": 0})
    # 场景挂关节根（Blender 导入器的 bind-pose 计算要求关节在场景图内）
    # 与 mesh 节点。
    scenes_nodes = [0, mesh_node_index]

    json_obj = {
        "asset": {"version": "2.0", "generator": "primal robot_placeholder_glb"},
        "scene": 0,
        "scenes": [{"nodes": scenes_nodes}],
        "nodes": nodes,
        "skins": [{"name": "robot_skin", "joints": list(range(n_joint)),
                   "inverseBindMatrices": 6}],
        "meshes": [{"name": "robot_body", "primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2,
                           "JOINTS_0": 3, "WEIGHTS_0": 4},
            "indices": 5, "mode": 4}]}],
        "animations": [{"name": "idle", "samplers": [
            {"input": 7, "output": 8, "interpolation": "LINEAR"}],
            "channels": [
                {"sampler": 0, "target": {"node": 0, "path": "rotation"}}]}],
        "buffers": [{"byteLength": len(bin_data)}],
        "bufferViews": bv,
        "accessors": ac,
    }
    import json
    json_text = json.dumps(json_obj, separators=(",", ":"))

    out = bytearray()
    append_u32(out, 0x46546C67)
    append_u32(out, 2)
    # glTF 规范：JSON 块用 0x20 空格对齐填充，chunk length 含填充——
    # 用 0x00 填充会让 Blender 导入器静默丢弃 BIN 块（gltf.buffers 空 →
    # KeyError: 0）。
    jt = json_text.encode()
    jtp = jt + b" " * ((4 - len(jt) % 4) % 4)
    append_u32(out, 12 + 8 + len(jtp) + 8 + len(bin_data))
    append_u32(out, len(jtp))
    append_u32(out, 0x4E4F534A)
    out += jtp
    append_u32(out, len(bin_data))
    append_u32(out, 0x004E4942)
    out += bin_data
    return bytes(out)


def main():
    ap = argparse.ArgumentParser(description="生成最小人形机器人 rigged GLB 占位夹具")
    ap.add_argument("--out", required=True, help="输出 .glb 路径")
    args = ap.parse_args()
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_bytes(build_glb())
    print(f"placeholder GLB written: {args.out} (joints={len(JOINTS)}, boxes={len(BOXES)}, tris={len(BOXES) * 12})")


if __name__ == "__main__":
    main()
