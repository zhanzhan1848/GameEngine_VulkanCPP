#!/usr/bin/env bash
# Run the same Engine + Jolt linked by TestDawnWASM, without a GPU or scene download.
set -euo pipefail
cd "$(dirname "$0")/../.."
build="${1:-build-play-tests}"
node --check wasm/play.js
if [[ ! -f "$build/CMakeCache.txt" ]]; then
  emcmake cmake -S . -B "$build" -DENABLE_WEBGPU=ON -DPRIMAL_DAWN_REMOTE_ASSETS=ON \
    -DPRIMAL_ENABLE_SOFT_BODY=ON -DPRIMAL_BUILD_WEB_PLAY_TESTS=ON -DCMAKE_BUILD_TYPE=MinSizeRel
fi
cmake --build "$build" --target play_world play_cloth play_robot --parallel
for test in world cloth robot; do
  node "$build/play-tests/play_${test}.js"
done
