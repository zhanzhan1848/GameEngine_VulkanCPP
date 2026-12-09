#!/usr/bin/env bash
# runtime-ui S3/T3.4 Gate A（A01 补充）：编辑器 ui.preview.capture 与 Player PNG 基线逐像素对账。
# 前置：PrimalEditor_Avalonia（DebugEditor）已启动且 editor.ping 正常；原生库需含 UiLoadDocumentJson 锚点。
# 注意：会替换编辑器当前打开的 UI 文档（ui.doc.open），仅用于本地/实机验收，不进 CI。
# 用法：
#   ./scripts/runtime_ui_t34_editor_parity.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

WIDTH="${WIDTH:-1280}"
HEIGHT="${HEIGHT:-720}"
THRESH="${THRESH:-0}"
OUT_DIR="${OUT_DIR:-$ROOT/Testing/RuntimeUI/out}"
BASE_DIR="$ROOT/Testing/RuntimeUI/baselines"
PRIMAL="$ROOT/scripts/primal.sh"

mkdir -p "$OUT_DIR"

if ! "$PRIMAL" editor.ping >/dev/null 2>&1; then
  echo "[t34-parity] 编辑器未运行（editor.ping 失败）；先启动 PrimalEditor_Avalonia 再重试" >&2
  exit 5
fi

compare_one() {
  local name="$1" fixture="$2"
  local out="$OUT_DIR/editor_${name}_${WIDTH}x${HEIGHT}.png"
  local base="$BASE_DIR/${name}_${WIDTH}x${HEIGHT}.png"
  [[ -f "$base" ]] || { echo "[t34-parity] missing baseline $base"; exit 4; }

  echo "[t34-parity] editor capture $name ← $fixture"
  "$PRIMAL" ui.doc.open "{\"path\":\"$fixture\"}" >/dev/null
  "$PRIMAL" ui.preview.capture "{\"path\":\"$out\",\"width\":$WIDTH,\"height\":$HEIGHT}" >/dev/null

  echo "[t34-parity] diff $name vs Player baseline (threshold=$THRESH)"
  dotnet run --project "$ROOT/Tools/PngDiff/PngDiff.csproj" -c Release -- \
    "$out" "$base" --threshold "$THRESH" \
    --heatmap "$OUT_DIR/editor_${name}_heat.png"
}

compare_one "s3_game" "$ROOT/Testing/RuntimeUI/fixtures/hud_s2_game.pui.json"
compare_one "s3_industrial" "$ROOT/Testing/RuntimeUI/fixtures/hud_s2_industrial.pui.json"

echo "[t34-parity] editor↔Player parity check finished"
