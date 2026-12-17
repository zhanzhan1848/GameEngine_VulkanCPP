#!/usr/bin/env bash
# runtime-ui 门禁 C（引擎侧 CPU 预算）：S1 C01（100 控件布局+指令生成 ≤1.0 ms）与 S2 C01（50 WorldAnchor + 30 Hz 折线 ≤2.0 ms）。
# 直接编译 Engine/UI 源码与 Testing/RuntimeUI/bench/gate_c_engine_bench.cpp（不链接整个引擎，不改 CMake）。
# 用法：
#   ./scripts/runtime_ui_s3_gate_c_engine.sh          # Release(-O2) + Debug(-O0) 各跑一次
#   MODES=release ./scripts/runtime_ui_s3_gate_c_engine.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

OUT_DIR="${OUT_DIR:-$ROOT/Testing/RuntimeUI/out}"
MODES="${MODES:-release debug}"
mkdir -p "$OUT_DIR"
BIN_DIR="$(mktemp -d /tmp/primal_gate_c_XXXX)"
trap 'rm -rf "$BIN_DIR"' EXIT

SRC=(
  Engine/UI/UiDocument.cpp
  Engine/UI/UiLayoutEngine.cpp
  Engine/UI/UiFontAtlas.cpp
  Engine/UI/UiDrawList.cpp
  Engine/UI/UiInput.cpp
  Engine/UI/UiRuntime.cpp
  Engine/UI/UiSoftwareRaster.cpp
  Engine/UI/UiEvaluator.cpp
  Engine/UI/UiWorldAnchor.cpp
  Engine/UI/UiTheme.cpp
  Engine/UI/UiComponent.cpp
  Testing/RuntimeUI/bench/gate_c_engine_bench.cpp
)
INC=(-I. -IEngine -Ithird_party/stb)
REPORT="$OUT_DIR/gate_c_engine.txt"
: > "$REPORT"

for mode in $MODES; do
  case "$mode" in
    release) flags=(-O2 -DNDEBUG) ;;
    debug)   flags=(-O0 -g) ;;
    *) echo "unknown mode: $mode" >&2; exit 2 ;;
  esac
  exe="$BIN_DIR/bench_$mode"
  echo "[gate-c-engine] compile $mode"
  # third_party/stb_image_write.h 内部 sprintf 的废弃告警与本测量无关，屏蔽以免噪声。
  clang++ -std=c++20 -Wno-deprecated-declarations "${flags[@]}" "${INC[@]}" "${SRC[@]}" -o "$exe"
  echo "[gate-c-engine] run $mode"
  "$exe" "$mode" | tee -a "$REPORT"
done
echo "[gate-c-engine] report: $REPORT"
