#!/bin/bash
# Build a diagnostic copy of the macOS Player main; all outputs stay in the supplied folder.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
out=${1:?Pass an empty build directory outside the source tree.}
mkdir -p "$out"
out=$(cd "$out" && pwd)
native=${2:-"$root/Darwin/Debug"}
native=$(cd "$native" && pwd)
[[ -f "$native/libEngineDLL.dylib" ]] || { echo "Missing libEngineDLL in $native" >&2; exit 1; }
[[ ! -e "$out/PrimalPlayerS0" ]] || { echo "Choose a fresh build directory" >&2; exit 1; }

player="$root/Tools/PrimalPlayer"
flags=(-std=c++20 -g -fno-exceptions -ffast-math -mmacosx-version-min=14.0)
cxx=/usr/bin/clang++
"$cxx" "${flags[@]}" -DGameplayRegisterNamedEntity=S0RegisterNamedEntity \
    -DPipelineTick=S0PipelineTick -DPipelineRenderFrame=S0RenderFrame \
    -DBlitRenderTargetToSurface=S0Blit -DPlayerWindowPump=S0WindowPump \
    -c "$player/main.cpp" -o "$out/main.o"
"$cxx" "${flags[@]}" -c "$player/player_window.mm" -o "$out/window.o"
"$cxx" "${flags[@]}" -fobjc-arc -c "$player/PlayerContentUI.mm" -o "$out/content_ui.o"
"$cxx" "${flags[@]}" -I"$root/EngineDLL" -I"$player" \
    -c "$root/Testing/RuntimeClockS0/observer.cpp" -o "$out/observer.o"
fbx="$root/third_party/FBX_SDK/Mac/lib"
"$cxx" "${flags[@]}" "$out/main.o" "$out/window.o" "$out/content_ui.o" "$out/observer.o" \
    "$native/libEngineDLL.dylib" "-Wl,-rpath,$native" "-Wl,-rpath,$fbx/debug" "-Wl,-rpath,$fbx/release" \
    -framework Cocoa -framework Metal -framework QuartzCore -framework AVFoundation \
    -o "$out/PrimalPlayerS0"
# The deployed dylib has a loader-relative install name. Preserve the ordinary
# Player's native search path when moving the diagnostic executable between runs.
install_name_tool -change @loader_path/libEngineDLL.dylib @rpath/libEngineDLL.dylib "$out/PrimalPlayerS0"
codesign --force --sign - "$out/PrimalPlayerS0"
printf '%s\n' "$out/PrimalPlayerS0"
