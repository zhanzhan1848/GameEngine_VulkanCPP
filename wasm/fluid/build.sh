#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
output=${1:?usage: build.sh output_directory}
mkdir -p "$output"
temp=$(mktemp -d)
trap 'rm -rf "$temp"' EXIT
python3 "$root/wasm/fluid/case-config.py" "$temp/FluidReferenceCases.h"
em++ -std=c++20 -O3 -DNDEBUG -DPRIMAL_FLUID_SERIAL -I"$temp" -I"$root" -I"$root/Engine" \
  "$root/wasm/fluid/native.cpp" "$root/Engine/Fluid/SmokeVolume.cpp" \
  "$root/Engine/Fluid/LiquidSolver.cpp" "$root/Engine/Fluid/LiquidSurfaceMesh.cpp" \
  "$root/Engine/Fluid/WaterFountain.cpp" "$root/Engine/Fluid/OceanSurface.cpp" "$root/Engine/Fluid/OceanWaveMesh.cpp" \
  "$root/Engine/Fluid/CoupledWaterSphere.cpp" --no-entry \
  -sMODULARIZE=1 -sEXPORT_ES6=1 -sENVIRONMENT=worker,web,node \
  -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=33554432 -sMAXIMUM_MEMORY=268435456 \
  -sEXPORTED_RUNTIME_METHODS='["HEAPU8","HEAPU32","HEAPF32","UTF8ToString"]' \
  -sEXPORTED_FUNCTIONS='["_fluid_reset","_fluid_reset_quality","_fluid_advance","_fluid_particle_count","_fluid_step","_fluid_push","_fluid_time","_fluid_extinction","_fluid_error","_fluid_vertices","_fluid_vertex_count","_fluid_indices","_fluid_index_count","_fluid_volume","_fluid_smoke_bounds","_fluid_material","_fluid_nx","_fluid_ny","_fluid_nz","_fluid_stats","_fluid_floor_clearance"]' \
  -o "$output/fluid-native.mjs"
