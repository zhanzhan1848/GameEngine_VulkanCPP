#!/bin/bash
# build_spv.sh — compile Forward/ GLSL shaders to SPIR-V for Vulkan.
#
# T4.6.5 part 2: Each Metal .metal shader in Engine/Graphics/Metal/shaders/Forward/
# gets a hand-ported GLSL counterpart here. glslangValidator compiles each .vert/.frag
# to a stage-suffixed .spv file consumed by ForwardSceneRenderer.
#
# Naming convention: <Name>.vert.spv and <Name>.frag.spv with entry point "main".
# C++ LoadShaderSource dispatches on ShaderStage to pick the suffix.
#
# Requirements:
#   - glslangValidator (/usr/local/bin or brew)
#
# Re-run after touching any source:
#     ./build_spv.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

GLSLANG=${GLSLANG:-glslangValidator}

# Shader name → "vert", "frag", or "both"
# Maps to ForwardSceneRenderer::CreateShaders() load() calls (cpp:536-568)
declare -a SHADERS=(
    # name                stages
    "DepthOnly            vert"
    "Skybox               vert frag"
    "Blit                 vert frag"   # Final LDR copy; ToneMappingPass owns HDR -> LDR conversion
    "UiOverlay            frag"        # HUD preserves source alpha; reuses Blit.vert
    "GBuffer              vert frag"
    "GBufferAlphaClip     vert frag"
    "GBufferUnlit         vert frag"
    "GBufferFoliage       vert frag"
    "GBufferWater         vert frag"
    "GBufferTransparent   vert frag"
    # VT M2.14: GBuffer 的 VT 采样变体(vertex 复用 GBuffer.vert,仅 frag)
    "GBufferVT            frag"
    # T4.6.5 part 14: Metal ForwardTransparency.metal has 4 entry points; Vulkan
    # splits into one SPIR-V per entry point → ForwardWater.{vert,frag} and
    # ForwardTransparent.{vert,frag}. Each .spv has a single `main` entry.
    "ForwardWater         vert frag"
    "ForwardTransparent   vert frag"
    "StreamingGBuffer     vert frag"
    # T4.6.5 part 24.10: minimal graphics variant for DeferredLightingModule.
    # The existing DeferredLighting.spv at the parent dir is the compute-shader
    # variant ported from Dawn WGSL. This graphics variant matches the module's
    # 9-binding descriptor set layout (Forward/DeferredLighting.vert+frag).
    "DeferredLighting     vert frag"
    # D3D12 M1 F1-7: minimal forward set for the shared test host
    # (TestRHISponzaShared). Single-source GLSL also feeding the D3D12 chain
    # (scripts/build_d3d12_shaders.py).
    "M1Forward            vert frag"
    # D3D12 M2 F2-5: shadow depth VS (single cascade) + lit FS reusing
    # M1Forward.vert. Single-source GLSL also feeding the D3D12 chain.
    "M2ShadowDepth        vert"
    "M2ForwardLit         frag"
    # D3D12 M3 F3-2: post full-screen triangle VS + exposure/ACES FS.
    # Single-source GLSL also feeding the D3D12 chain.
    "M3Post               vert frag"
    # D3D12 M4 F4-2: deferred GBuffer MRT writer (vert = M1Forward variant,
    # frag writes 3 RTs). Single-source GLSL also feeding the D3D12 chain.
    "M4GBuffer            vert frag"
    # D3D12 M4 F4-3: deferred full-screen light FS (vertex stage reuses
    # M3Post.vert bytes — no separate M4 vert file).
    "M4DeferredLight      frag"
    "M5Cull               comp"
    "M5Mipmap             comp"
    # D3D12 M6 F6-2: probe-grid GI temporal accumulation compute (EMA over
    # the inject-produced SH grid; typed UAV load + 3D SRV history).
    # Single-source GLSL also feeding the D3D12 chain.
    "M6ProbeAccum         comp"
    # D3D12 M6 GI rebuild: direct-only deferred light FS (MRT direct +
    # direct-diffuse; replaces M4DeferredLight in GI mode) + SH-L1 probe
    # inject compute (replaces the analytic M6ProbeBake) + independent
    # indirect resolve FS + single direct+indirect composite FS. Vertex
    # stages reuse M3Post.vert bytes. Single-source GLSL also feeding the
    # D3D12 chain.
    "M6DeferredDirect     frag"
    "M6ProbeInject        comp"
    "M6GIResolve          frag"
    "M6Composite          frag"
)

for entry in "${SHADERS[@]}"; do
    set -- $entry
    name=$1; shift
    for stage in "$@"; do
        src="${name}.${stage}"
        if [ -f "$src" ]; then
            out="${name}.${stage}.spv"
            echo "[compile] $src → $out"
            "$GLSLANG" -V100 -S "$stage" "$src" -o "$out"
        else
            echo "[skip]    $src not yet authored"
        fi
    done
done

"$GLSLANG" -V100 -DPRIMAL_FORWARD_HDR=1 Blit.frag -o SceneBlit.frag.spv

"${PRIMAL_SHADER_PYTHON:-python3}" "$SCRIPT_DIR/../../../../../scripts/build_builtin_scene_shaders.py" \
    --vulkan-multilight "$SCRIPT_DIR/DeferredMultiLightArray.frag.spv"

echo
echo "Done. Generated .spv files:"
ls -1 *.spv 2>/dev/null || echo "  (none)"
