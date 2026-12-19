#!/usr/bin/env bash
# Exercise the actual WebAssembly solvers and rig without a GPU or a scene download.
set -euo pipefail
cd "$(dirname "$0")/../.."
out="${1:-build-play-tests}"
mkdir -p "$out"
flags=(-O2 -std=c++20 -I. -IEngine -IEngine/Common -include Engine/Common/WasmStdIncludeShim.h -sENVIRONMENT=node)
em++ "${flags[@]}" wasm/tests/play_world.cpp EngineTest/IntegrationTests/DawnPlayWorld.cpp \
  Engine/Graphics/Utilities/BVH.cpp -o "$out/world.js"
node "$out/world.js"
em++ "${flags[@]}" wasm/tests/play_cloth.cpp Engine/Simulation/SoftBodyCook.cpp -o "$out/cloth.js"
node "$out/cloth.js"
em++ "${flags[@]}" wasm/tests/play_robot.cpp EngineTest/IntegrationTests/DawnPlayRobot.cpp \
  --embed-file wasm/robot/robot.play --embed-file wasm/tests/play_robot.cpp -o "$out/robot.js"
node "$out/robot.js"
