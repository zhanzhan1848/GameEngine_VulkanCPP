# WebGPU SwiftShader single-tier diagnostic report

Date: 2026-12-11
Branch: feat/render-resource-spatial
Worker: task_77c523588a3d

## Gate rule change (owner)

- `software_compat` with verified mode report count = 0 must be `status=failed`.
- `deviceInitialized` alone is not acceptance evidence.
- GitHub Actions run 48612589682 (SHA 3ff27706) must not be used as sign-off.

## Local environment

- Host: macOS (darwin), Chrome 158 available at `/Applications/Google Chrome.app/...`
- Same-SHA WASM deploy bundle (`TestDawnWASM.js` / `.wasm` / `wasm.html`): **not present** locally (`WASM/`, `build_wasm/`, `out/wasm-deploy/` empty/missing).
- SwiftShader / software WebGPU adapter: **not exercised** on this host (no deploy artifact; macOS Chrome defaults to Metal ANGLE).

## Diagnostic entry added

```sh
# Single tier + 256x144 + constrained spp (diagnostic, not P0 spec)
node Testing/DynamicGI/verify_webgpu_browser.mjs \
  "$P0_WASM_DEPLOY" /tmp/webgpu-diag \
  constrained 12 256x144 64

# Equivalent env form
PRIMAL_WEBGPU_DIAGNOSTIC=1 PRIMAL_WEBGPU_RESOLUTION=256x144 PRIMAL_WEBGPU_SPP=64 \
  node Testing/DynamicGI/verify_webgpu_browser.mjs \
  "$P0_WASM_DEPLOY" /tmp/webgpu-diag constrained 12
```

URL params forwarded to WASM: `width`, `height`, `spp`, `diagnostic=1`.
C++ (`TestDawnMain.cpp` / `DawnWebWorldGISuite` / `DawnSponza`) honors these after a WASM rebuild.

## Boundary scale-up (to run on SwiftShader CI / Linux-Windows runner)

After a same-SHA WASM rebuild that includes the URL width/height/spp hooks:

1. `constrained 12 256x144 64` — if completes, note elapsed time and whether WaitForCompletion fired.
2. Raise resolution: `512x288`, then `1280x720` at spp=64.
3. Raise spp at the largest size that completed: 128, then 256.
4. Optionally add `mode 11 constrained` at the working size.

Record into `/tmp/webgpu-diag/browser-webgpu-summary.json` and rebuild receipt:

```sh
python3 Tools/RenderBaseline/webgpu_receipt.py \
  --summary /tmp/webgpu-diag/browser-webgpu-summary.json \
  --wasm-manifest "$P0_WASM_DEPLOY/wasm-bundle-manifest.json" \
  --sha "$(git rev-parse HEAD)" \
  --run-id "diag-local" \
  --chrome-exit-code $? \
  --out /tmp/webgpu-diag/webgpu-browser-receipt.json
```

## Local verification completed without GPU diag

- `node --test Testing/DynamicGI/test_verify_webgpu_browser.mjs` → 27/27 pass
- `python3 -m unittest discover -s Tools/RenderBaseline -p "test_*.py"` → 27/27 pass
- `python3 Tools/RenderBaseline/run_p0_local.py` → pass
- `python3 Tools/RenderBaseline/run_p1_local.py` → all_passed=True
