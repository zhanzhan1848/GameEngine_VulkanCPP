#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
python3 "$root/wasm/fluid/case-config.py" "$dir/FluidReferenceCases.h"
"${CXX:-c++}" -std=c++20 -O2 -DPRIMAL_FLUID_SERIAL -I"$dir" -I"$root" -I"$root/Engine" \
  "$root/wasm/fluid/native.cpp" "$root/Engine/Fluid/SmokeVolume.cpp" \
  "$root/Engine/Fluid/LiquidSolver.cpp" "$root/Engine/Fluid/LiquidSurfaceMesh.cpp" \
  "$root/Engine/Fluid/WaterFountain.cpp" "$root/Engine/Fluid/OceanSurface.cpp" "$root/Engine/Fluid/OceanWaveMesh.cpp" \
  "$root/Engine/Fluid/CoupledWaterSphere.cpp" "$root/wasm/fluid/test-native.cpp" -o "$dir/fluid-tests"
"$dir/fluid-tests"
