#!/usr/bin/env bash
# runtime-ui S3/T3.4 Gate A：Player headless PNG dump vs committed baselines。
# 用法：
#   ./scripts/runtime_ui_t34_gate_a.sh              # 对比
#   UPDATE_BASELINES=1 ./scripts/runtime_ui_t34_gate_a.sh  # 重生基线
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

WIDTH="${WIDTH:-1280}"
HEIGHT="${HEIGHT:-720}"
THRESH="${THRESH:-1}"
# 跨平台 CI 像素对账默认关闭系统字体（三端统一走内置确定性图集）；本地视觉验证可传 PRIMAL_UI_NO_SYSTEM_FONT=0
export PRIMAL_UI_NO_SYSTEM_FONT="${PRIMAL_UI_NO_SYSTEM_FONT:-1}"
OUT_DIR="${OUT_DIR:-$ROOT/Testing/RuntimeUI/out}"
BASE_DIR="$ROOT/Testing/RuntimeUI/baselines"
SCENE="${SCENE:-$ROOT/EngineTest/GameplayTests/fixtures/player_smoke/scene.primalrun}"

mkdir -p "$OUT_DIR" "$BASE_DIR"

find_player() {
  local c
  for c in \
    "$ROOT/Darwin/Debug/PrimalPlayer" \
    "$ROOT/Darwin/DebugEditor/PrimalPlayer" \
    "$ROOT/build/PrimalPlayer" \
    "$ROOT/build-rui/Release/PrimalPlayer.exe"
  do
    if [[ -x "$c" ]]; then echo "$c"; return 0; fi
  done
  return 1
}

PLAYER="$(find_player || true)"
if [[ -z "${PLAYER}" ]]; then
  echo "[t34] building PrimalPlayer (Darwin/Debug)…"
  cmake -S . -B Darwin/Debug -DCMAKE_BUILD_TYPE=Debug -DBUILD_CONTENT_TOOLS=OFF >/dev/null
  cmake --build Darwin/Debug --target PrimalPlayer --parallel "$(sysctl -n hw.ncpu 2>/dev/null || nproc)"
  PLAYER="$(find_player)"
fi
[[ -x "$PLAYER" ]] || { echo "[t34] PrimalPlayer not found"; exit 2; }
echo "[t34] player=$PLAYER"

dump_one() {
  local name="$1" fixture="$2"
  local out="$OUT_DIR/${name}_${WIDTH}x${HEIGHT}.png"
  local base="$BASE_DIR/${name}_${WIDTH}x${HEIGHT}.png"
  echo "[t34] dump $name ← $fixture"
  # headless 与 --width/--height 互斥；默认视口即 1280×720（与 WIDTH/HEIGHT 约定一致）
  "$PLAYER" --headless \
    --scene "$SCENE" \
    --logic-steps 1 \
    --ui-doc "$fixture" \
    --ui-dump-png "$out" 2>"$OUT_DIR/${name}.log" || {
      echo "[t34] player failed; log:"; tail -40 "$OUT_DIR/${name}.log" || true
      exit 3
    }
  [[ -f "$out" ]] || { echo "[t34] missing dump $out"; exit 3; }
  if [[ "${UPDATE_BASELINES:-0}" == "1" ]]; then
    cp -f "$out" "$base"
    echo "[t34] baseline updated: $base"
  else
    [[ -f "$base" ]] || { echo "[t34] missing baseline $base (run UPDATE_BASELINES=1)"; exit 4; }
    echo "[t34] diff $name (threshold=$THRESH)"
    dotnet run --project "$ROOT/Tools/PngDiff/PngDiff.csproj" -c Release -- \
      "$out" "$base" --threshold "$THRESH" \
      --heatmap "$OUT_DIR/${name}_heat.png"
  fi
}

dump_one "s3_game" "$ROOT/Testing/RuntimeUI/fixtures/hud_s2_game.pui.json"
dump_one "s3_industrial" "$ROOT/Testing/RuntimeUI/fixtures/hud_s2_industrial.pui.json"

echo "[t34] Gate A Player PNG dump OK"
exit 0
