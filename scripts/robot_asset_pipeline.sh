#!/usr/bin/env bash
# AI 生成骨骼机器人资产管线（一键/分段驱动）。
#
# 五段管线：
#   placeholder  程序化生成占位 rigged GLB（无 key 冒烟输入）
#   zone         Blender 无头拆三材质槽（金属/镜面/发光，engine 零改动）
#   verify       ContentTools CookCharacter 契约验证（joints/蒙皮/动画断言）
#   generate     Meshy v2 多视图生成（需 MESHY_API_KEY，Pro 计划）
#   rig          Meshy auto-rig + walk/run 动画（需 MESHY_API_KEY）
#   import       编辑器 aiasset.import（需编辑器在 GUI 会话运行且已开项目）
#   all          placeholder→zone→verify 无 key 全链；有 key 时另含 generate/rig
#
# 用法：
#   scripts/robot_asset_pipeline.sh placeholder          # 产出 out/robot_placeholder.glb
#   scripts/robot_asset_pipeline.sh zone <in.glb> [zones.json]
#   scripts/robot_asset_pipeline.sh verify <in.glb>
#   scripts/robot_asset_pipeline.sh generate <正面图> <侧图> <背图>
#   scripts/robot_asset_pipeline.sh rig <remoteTask 或本地 .glb>
#   scripts/robot_asset_pipeline.sh import <in.glb> [name]
#   scripts/robot_asset_pipeline.sh all                  # 无 key 冒烟全链
# 产物目录：/tmp/robot_pipe/（临时，不入 Git；正式资产经 import 进项目 Content/AiAssets/）
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${ROBOT_PIPE_OUT:-/tmp/robot_pipe}"
BLENDER="/Applications/Blender.app/Contents/MacOS/Blender"
[ -x "$BLENDER" ] || { echo "Blender 未安装（/Applications/Blender.app）"; exit 2; }

mkdir -p "$OUT"

placeholder() {
  python3 "$REPO/scripts/robot_placeholder_glb.py" --out "$OUT/robot_placeholder.glb"
}

zone() {
  local in="${1:?用法: zone <in.glb> [zones.json]}"
  local zones="${2:-}"
  local out="$OUT/$(basename "${in%.*}")_zoned.glb"
  local args=("$in" "$out")
  [ -n "$zones" ] && args+=("$zones")
  "$BLENDER" --factory-startup -b -P "$REPO/scripts/blender/robot_material_zones.py" -- "${args[@]}"
  echo "zoned: $out"
}

verify() {
  local in="${1:?用法: verify <in.glb>}"
  python3 "$REPO/scripts/robot_asset_verify.py" --glb "$in" --workdir "$OUT/cooked_$(basename "${in%.*}")"
}

generate() {
  [ -n "${MESHY_API_KEY:-}" ] || { echo "需要 MESHY_API_KEY（Meshy API 需 Pro 计划）"; exit 2; }
  [ $# -ge 1 ] || { echo "用法: generate <正面图> [侧图] [背图]（jpg/png/webp，A-pose）"; exit 2; }
  # CLI 参数为 JSON 形态（primal.sh <verb> '{"key":value}'）；python 构造避免
  # 路径转义/空格问题。
  local payload
  payload=$(python3 -c 'import json,sys; print(json.dumps({"provider":"meshy","image_paths":sys.argv[1:],"pbr":True}))' "$@")
  ./scripts/primal.sh aiasset.generate "$payload"
  echo "生成任务已提交（后台）；task.status 查进度。完成后 rig <remoteTask>。"
}

rig() {
  [ -n "${MESHY_API_KEY:-}" ] || { echo "需要 MESHY_API_KEY"; exit 2; }
  local target="${1:?用法: rig <remoteTask-id | 本地.glb>}"
  local payload
  if [[ "$target" == *.glb ]]; then
    payload=$(python3 -c 'import json,sys; print(json.dumps({"provider":"meshy","path":sys.argv[1],"animation_type":"biped","animations":True}))' "$target")
  else
    payload=$(python3 -c 'import json,sys; print(json.dumps({"provider":"meshy","remote_task":sys.argv[1],"animation_type":"biped","animations":True}))' "$target")
  fi
  ./scripts/primal.sh aiasset.rig "$payload"
  echo "rig 任务已提交（后台）；task.status 查进度，artifacts 看 .skel/.anims 与 walk/run GLB。"
}

import() {
  local in="${1:?用法: import <in.glb> [name]}"
  local name="${2:-$(basename "${in%.*}")}"
  local payload
  payload=$(python3 -c 'import json,sys; print(json.dumps({"path":sys.argv[1],"name":sys.argv[2]}))' "$in" "$name")
  ./scripts/primal.sh aiasset.import "$payload"
  echo "导入任务已提交（后台）；task.status 查进度，asset.list 查注册结果。"
}

case "${1:-all}" in
  placeholder) placeholder ;;
  zone)        shift; zone "$@" ;;
  verify)      shift; verify "$@" ;;
  generate)    shift; generate "$@" ;;
  rig)         shift; rig "$@" ;;
  import)      shift; import "$@" ;;
  all)
    placeholder
    verify "$OUT/robot_placeholder.glb"
    zone "$OUT/robot_placeholder.glb"
    verify "$OUT/robot_placeholder_zoned.glb"
    echo ""
    echo "=== 无 key 冒烟全链 PASS ==="
    if [ -n "${MESHY_API_KEY:-}" ]; then
      echo "检测到 MESHY_API_KEY：正式生成请跑"
      echo "  scripts/robot_asset_pipeline.sh generate <正面图> <侧图> <背图>"
    else
      echo "生成段需 MESHY_API_KEY（Meshy API 需 Pro 计划 \$20/月）；"
      echo "免费替代：Meshy 网页手动生成+绑骨下载 GLB 后跑"
      echo "  scripts/robot_asset_pipeline.sh zone <下载件.glb>"
      echo "  scripts/robot_asset_pipeline.sh verify <zoned.glb>"
      echo "  scripts/robot_asset_pipeline.sh import <zoned.glb> robot_v1"
    fi
    echo "编辑器闭环（GUI 会话内；项目路径按实际存在的项目调整）："
    echo "  PRIMAL_OPEN_PROJECT=\$PWD/projects_test/TestProject_01_moved/TestProject_01.primal \\"
    echo "    Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia &"
    echo "  ./scripts/primal.sh aiasset.import '{\"path\":\"$OUT/robot_placeholder_zoned.glb\",\"name\":\"robot_v1\"}'"
    ;;
  *) echo "未知 stage: $1"; exit 2 ;;
esac
