# 机器人 GLB 材质三区分区（Blender 无头脚本，bpy，兼容 4.2.x）。
#
# 输入一张 AI 生成的 GLB（Meshy rigged 件：单材质 + 烘焙贴图 + 骨骼蒙皮），
# 按「主体金属 / 镜面板 / 发光条」拆材质槽——只改材质槽归属与 PBR 参数，
# 不动几何与 armature/skin，导出后引擎 CookCharacter 契约不变。
#
# 分区判据（概念图默认，可在 zones.json 覆盖）：
#   发光槽 emissive：面片基色为青色系（色相 0.45–0.62 且饱和度 > 0.25）
#   镜面槽 mirror  ：空间盒体选中（zones.json 的 mirror_boxes，模型站立
#                    Y-up 原点姿势；无配置则不产镜面槽）
#   内衬槽 trim    ：基色暗（明度 < 0.25）
#   装甲槽 armor   ：其余（metallic=1, roughness=0.35）
#
# 用法：
#   /Applications/Blender.app/Contents/MacOS/Blender -b -P robot_material_zones.py -- \
#       <in.glb> <out.glb> [zones.json]
# zones.json 可选字段（均可省略，缺省走上面判据）：
#   { "mirror_boxes": [{"min": [x,y,z], "max": [x,y,z]}, ...],
#     "emission_strength": 3.0, "mirror_roughness": 0.08, "armor_roughness": 0.35,
#     "trim_roughness": 0.6 }
# 退出码 0=成功；分区统计打印到 stdout。
import json
import colorsys
import math
import sys

import bpy

# ---------------- 参数解析（-- 之后） ----------------

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    print("[robot_material_zones] 用法: blender -b -P robot_material_zones.py -- <in.glb> <out.glb> [zones.json]")
    sys.exit(2)
IN_GLB, OUT_GLB = argv[0], argv[1]
ZONES_PATH = argv[2] if len(argv) > 2 else None

cfg = {
    "mirror_boxes": [],
    "emission_strength": 3.0,
    "mirror_roughness": 0.08,
    "armor_roughness": 0.35,
    "trim_roughness": 0.6,
    "armor_metallic": 1.0,
    "mirror_metallic": 1.0,
}
if ZONES_PATH:
    with open(ZONES_PATH, "r", encoding="utf-8") as f:
        cfg.update(json.load(f))

# ---------------- 导入 ----------------

bpy.ops.wm.read_homefile(use_empty=True)
bpy.ops.import_scene.gltf(filepath=IN_GLB)

mesh_objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
if not mesh_objs:
    print("[robot_material_zones] GLB 内没有网格对象")
    sys.exit(3)

# 取源 PBR 贴图：沿 Principled BSDF 输入回溯 Base Color / Normal / MR。
def _trace_image(socket, visited=None):
    if socket is None or not socket.is_linked:
        return None
    if visited is None:
        visited = set()
    for link in socket.links:
        node = link.from_node
        if node in visited:
            continue
        visited.add(node)
        if node.type == "TEX_IMAGE" and node.image:
            return node.image
        for inp in node.inputs:
            img = _trace_image(inp, visited)
            if img is not None:
                return img
    return None


def find_pbr_images(obj):
    base_img = normal_img = mr_img = None
    for slot in obj.material_slots:
        mat = slot.material
        if not mat or not mat.use_nodes:
            continue
        bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf is None:
            continue
        base_img = base_img or _trace_image(bsdf.inputs.get("Base Color"))
        normal_img = normal_img or _trace_image(bsdf.inputs.get("Normal"))
        mr_img = mr_img or _trace_image(bsdf.inputs.get("Roughness")) or _trace_image(bsdf.inputs.get("Metallic"))
    return base_img, normal_img, mr_img


def find_basecolor_image(obj):
    base_img, _, _ = find_pbr_images(obj)
    return base_img


# 大贴图（4K=67M 分量）逐点访问 image.pixels 是 O(N) RNA 调用，几十万面
# 逐面采样会慢到不可用——foreach_get 一次性进 numpy 后再索引。
import numpy as _np

_px_cache = {}


def _image_buffer(image):
    if image.name in _px_cache:
        return _px_cache[image.name]
    w, h = image.size
    buf = _np.empty(w * h * image.channels, dtype=_np.float32)
    image.pixels.foreach_get(buf)
    _px_cache[image.name] = (w, h, image.channels, buf)
    return _px_cache[image.name]


def sample_image_rgb(image, u, v):
    """最近邻采样（UV 环绕），返回线性近似 RGB (0-1)。"""
    w, h, ch, buf = _image_buffer(image)
    if w == 0 or h == 0:
        return None
    x = int((u % 1.0) * (w - 1))
    y = int((v % 1.0) * (h - 1))
    # glTF 上传时 Y 翻转；Blender image.pixels 按行主序自下而上。
    idx = (y * w + x) * ch
    rgb = buf[idx: idx + 3]
    # sRGB → 近似线性（贴图多为 sRGB 色彩空间）。
    return tuple(((float(c)) ** 2.2) if c > 0.003 else 0.0 for c in rgb)


def sample_vertex_rgb(obj, poly):
    attr = obj.data.color_attributes.active_color
    if attr is None:
        return None
    rgb = [0.0, 0.0, 0.0]
    for li in poly.loop_indices:
        c = attr.data[li].color
        rgb[0] += c[0]; rgb[1] += c[1]; rgb[2] += c[2]
    n = max(1, len(poly.loop_indices))
    return (rgb[0] / n, rgb[1] / n, rgb[2] / n)


def in_mirror_box(world_pos):
    for box in cfg["mirror_boxes"]:
        mn, mx = box["min"], box["max"]
        if all(mn[k] <= world_pos[k] <= mx[k] for k in range(3)):
            return True
    return False


def classify(rgb, world_pos):
    if in_mirror_box(world_pos):
        return "mirror"
    if rgb is None:
        return "armor"
    h, s, v = colorsys.rgb_to_hsv(rgb[0], rgb[1], rgb[2])
    if 0.45 <= h <= 0.62 and s > 0.25:
        return "emissive"
    if v < 0.25:
        return "trim"
    return "armor"

# ---------------- 分面归类 ----------------

counts = {"armor": 0, "mirror": 0, "emissive": 0, "trim": 0}
emissive_avg = [0.0, 0.0, 0.0]
depsgraph = bpy.context.evaluated_depsgraph_get()

for obj in mesh_objs:
    img = find_basecolor_image(obj)
    mesh = obj.data
    # 确保 UV 可用（贴图采样需要；占位夹具走顶点色不需要）。
    uv_layer = mesh.uv_layers.active.data if mesh.uv_layers.active else None
    for poly in mesh.polygons:
        world_pos = obj.matrix_world @ poly.center
        rgb = None
        if img is not None and uv_layer is not None:
            us = [uv_layer[li].uv for li in poly.loop_indices]
            u = sum(t[0] for t in us) / len(us)
            v = sum(t[1] for t in us) / len(us)
            rgb = sample_image_rgb(img, u, v)
        elif img is None:
            rgb = sample_vertex_rgb(obj, poly)
        zone = classify(rgb, world_pos)
        poly.material_index = {"armor": 0, "mirror": 1, "emissive": 2, "trim": 3}[zone]
        counts[zone] += 1
        if zone == "emissive" and rgb is not None:
            for k in range(3):
                emissive_avg[k] += rgb[k]

if counts["emissive"] > 0:
    emissive_avg = [c / counts["emissive"] for c in emissive_avg]
else:
    emissive_avg = [0.1, 0.9, 0.95]  # 未检出时回退概念图青色

# ---------------- 材质槽与 PBR 参数 ----------------

def make_material(name, base_rgb=None, base_image=None, normal_image=None, mr_image=None):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if base_image is not None:
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = base_image
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    elif base_rgb is not None:
        bsdf.inputs["Base Color"].default_value = (*base_rgb, 1.0)
    if normal_image is not None:
        ntex = nt.nodes.new("ShaderNodeTexImage")
        ntex.image = normal_image
        ntex.image.colorspace_settings.name = "Non-Color"
        nmap = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(ntex.outputs["Color"], nmap.inputs["Color"])
        nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    if mr_image is not None:
        mrtex = nt.nodes.new("ShaderNodeTexImage")
        mrtex.image = mr_image
        mrtex.image.colorspace_settings.name = "Non-Color"
        sep = nt.nodes.new("ShaderNodeSeparateColor")
        nt.links.new(mrtex.outputs["Color"], sep.inputs["Color"])
        nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
        nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])
    return mat, bsdf


# 显式建四个槽（顺序与 material_index 映射一致）。
source_image = source_normal = source_mr = None
for obj in mesh_objs:
    b, n, m = find_pbr_images(obj)
    source_image = source_image or b
    source_normal = source_normal or n
    source_mr = source_mr or m

mat_armor, bsdf_armor = make_material("robot_armor", (0.75, 0.77, 0.80), source_image, source_normal, source_mr)
mat_mirror, bsdf_mirror = make_material("robot_mirror", (0.85, 0.86, 0.88), source_image, source_normal, source_mr)
mat_emissive, bsdf_emissive = make_material("robot_emissive", tuple(emissive_avg))
mat_trim, bsdf_trim = make_material("robot_trim", (0.10, 0.11, 0.13), None, source_normal, source_mr)

bsdf_armor.inputs["Metallic"].default_value = cfg["armor_metallic"]
bsdf_armor.inputs["Roughness"].default_value = cfg["armor_roughness"]
bsdf_mirror.inputs["Metallic"].default_value = cfg["mirror_metallic"]
bsdf_mirror.inputs["Roughness"].default_value = cfg["mirror_roughness"]
bsdf_trim.inputs["Metallic"].default_value = 0.2
bsdf_trim.inputs["Roughness"].default_value = cfg["trim_roughness"]
# 发光槽：Base Color 黑 + Emission = 采样均值 × strength（glTF 导出为
# emissiveFactor + KHR_materials_emissive_strength，引擎 StandardPBR 消费）。
bsdf_emissive.inputs["Base Color"].default_value = (0.0, 0.0, 0.0, 1.0)
bsdf_emissive.inputs["Emission Color"].default_value = (*emissive_avg, 1.0)
bsdf_emissive.inputs["Emission Strength"].default_value = cfg["emission_strength"]
bsdf_emissive.inputs["Metallic"].default_value = 0.0
bsdf_emissive.inputs["Roughness"].default_value = 0.4

for obj in mesh_objs:
    mesh = obj.data
    mesh.materials.clear()
    mesh.materials.append(mat_armor)
    mesh.materials.append(mat_mirror)
    mesh.materials.append(mat_emissive)
    mesh.materials.append(mat_trim)

# ---------------- 导出 ----------------

bpy.ops.export_scene.gltf(
    filepath=OUT_GLB,
    export_format="GLB",
    export_skins=True,
    export_animations=True,
    export_yup=True,
)

total = sum(counts.values())
print(f"[robot_material_zones] done: faces armor={counts['armor']} mirror={counts['mirror']} "
      f"emissive={counts['emissive']} trim={counts['trim']} (total={total}) -> {OUT_GLB}")
