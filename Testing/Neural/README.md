# Neural N0 legacy baseline

Runtime source baseline: `441b851a7b9abe35be103df9359fcb14efce5f9e`.
[legacy-assets.sha256](legacy-assets.sha256) records the repository model, parity
and shader-source identities at that revision. Vulkan SPIR-V is generated locally
and identified separately for each device run. NR/FG model payloads and the
optional compiled MLX shim are local inputs.

## CPU parity

Run from the repository root. No engine build or submodules are required.

```sh
cmake -S Testing/Neural -B neural-build -DCMAKE_BUILD_TYPE=Release
cmake --build neural-build --config Release --parallel
ctest --test-dir neural-build -C Release -V --no-tests=error
```

B02 expects 64 v1 UV samples and 588 v2 interior channel values. The original tolerances
are 1e-6 for encoding and 2e-4 for inference. A separate 5×3 fixture checks zero padding
with four corner impulses and a constant field. The incomplete dataset must run v1 and
fail with a missing `denoiser_parity.bin` diagnostic.

## Legacy rendering entry points

All five path switches and the FG presentation switch require a leading `1` and
default to off. Test each path from a fresh process. Start with ordinary
`TestModularPipeline` and `TestVulkanSponzaRenderGraph` for the native path.
The Apple Vulkan `TestVulkanDLSSRenderGraph` harness enables NR and FG itself.
Run it serially with `DLSS_GATE_PRESENT=0` and `1` in clean environments.
It writes fixed paths under `/tmp`. Its model-ready assertion covers the
inference path, and final source selection requires frame evidence.

| Switch | Model and shader | Input and output | Default fallback |
| --- | --- | --- | --- |
| `PRIMAL_NEURAL_DEBUG` | `test_image.pnn`, Vulkan `MLPInfer`/debug-view pair or Metal `MLPInferDebug` | UV MLP to split reference/reconstruction, optional dump | Native frame |
| `PRIMAL_NEURAL_CAPTURE` | No model, Vulkan CapturePack/Update or Metal NeuralCapture | SPGI, depth and world normals to five RGBA32F planes ordered mean, variance, depth, normal, noisy | Native frame |
| `PRIMAL_NEURAL_DENOISE` | `denoiser.pnn`, Vulkan DenoisePack/Conv or Metal NeuralDenoise. Metal MLX uses `denoiser.safetensors` | Seven log-RGB/normal/depth features to diagnostic output | Metal MLX initialization can fall back to the kernel. Native frame stays selected |
| `PRIMAL_NEURAL_NR` | `weights/nr/NeuralRendering.dlssmodel`, DenoisePack and Apple MLX shim | Seven features to a diagnostic RGB result | Native GI |
| `PRIMAL_FRAMEGEN` | `weights/fg/framegen.safetensors`, Apple MLX shim | Two LDR frames to a candidate, FinalBlit can select it when presentation is enabled | Real frame |

| Path | Additional legacy environment settings and defaults |
| --- | --- |
| Debug | `PRIMAL_NEURAL_PNN` probes `EngineTest/assets/Neural/test_image.pnn`, `ContentTools/neural/build/test_image.pnn` and an old absolute workspace path. `PRIMAL_NEURAL_DUMP` defaults to no dump. |
| Capture | `PRIMAL_NEURAL_CAPTURE_FRAMES=256`, `PRIMAL_NEURAL_CAPTURE_TAKES=1`, `PRIMAL_NEURAL_CAPTURE_WARMUP=240`, `PRIMAL_NEURAL_CAPTURE_DIR=/tmp/neural_capture`, `PRIMAL_NEURAL_CAPTURE_TAG=scene`, `PRIMAL_NEURAL_CAPTURE_NEAR=0.1`, `PRIMAL_NEURAL_CAPTURE_FAR=1000`, `PRIMAL_NEURAL_CAPTURE_CAM_PATH` unset. Files use `take_<tag>_<index>.bin` and `.json`. |
| Denoise | `PRIMAL_NEURAL_DENOISE_PNN` defaults to `EngineTest/assets/Neural/denoiser.pnn` with an old absolute fallback when no override is supplied. `PRIMAL_NEURAL_DENOISE_BACKEND=kernel`, `PRIMAL_NEURAL_MLX_WEIGHTS` probes the test safetensors, `PRIMAL_NEURAL_DENOISE_DUMP` unset, `PRIMAL_NEURAL_DENOISE_DUMP_FRAME=300`. |
| NR | `PRIMAL_NEURAL_NR_PACKAGE` probes the local dlssmodel, `PRIMAL_NEURAL_NR_FUSED` defaults to enabled, `PRIMAL_NEURAL_NR_INTERVAL=6`, `PRIMAL_NEURAL_NR_DUMP` unset, `PRIMAL_NEURAL_NR_DUMP_FRAME=120`. |
| FG | `PRIMAL_FRAMEGEN_WEIGHTS` probes the local safetensors, `PRIMAL_FRAMEGEN_PHASE=0.5`, `PRIMAL_FRAMEGEN_PRESENT` off, `PRIMAL_FRAMEGEN_DUMP` unset, `PRIMAL_FRAMEGEN_DUMP_FRAME=300`. |
| MLX | `PRIMAL_NEURAL_MLX_LIB` probes `Tools/NeuralMLXShim/.build/release/libNeuralMLXShim.dylib` and `libNeuralMLXShim.dylib`. |

Key scripts at the source baseline are `scripts/batch_capture_m2.sh`,
`scripts/build_neural_mlx_metallib.sh`, and the locally supplied weight preparation
entry point `scripts/extract_dlss_weights.sh`. The N0 workflow uses the public CPU
fixtures. Record hardware observations with the actual GPU and model identities.

## Initial local observations

Apple M4 Pro, macOS 27.2.1, AppleClang 21.0, Release builds with isolated artifacts.
The Apple Vulkan driver was MoltenVK 1.4.1.

| Check | Observation |
| --- | --- |
| B02 CPU parity | 64 v1 samples, zero encoding error, maximum forward error 1.19209e-7. The 588 v2 values had a maximum error of 1.90735e-6. Removing the v2 parity file produced the expected failure. |
| Vulkan Capture | One 2560×1440 take of four frames went idle after writing. The original dataset reader accepted all five planes and reported finite values in all planes after depth conversion. |
| Vulkan Debug | Legacy compute pipeline requested `neural_mlp_infer` from a module that exposes `main`. Validation rejected the pipeline and the process aborted before it dumped a frame. |
| Vulkan Denoise | Legacy descriptor types for shader bindings 12–14 differed from the host layout. Validation reported the mismatch and the process faulted before readback. |
| MLX Denoise and FG | True-weight denoiser matched the PyTorch fixture to 3.67165e-5. The separate FG mechanism test produced 12,288 nonzero samples and passed the phase test. |
| Vulkan NR and FG | The legacy gate passed both presentation settings at frame 150. Each run completed and uploaded 22 NR results and wrote finite NR/FG dumps. FinalBlit input still needs frame evidence. |
| Native rendering smoke | Metal window setup failed during offline shader compilation because the Xcode Metal Toolchain component was absent. The standalone Vulkan Sponza target encountered an existing SPIR-V freshness failure in non-Neural shaders. |

The remaining baselines are Metal kernel execution in the full pipeline, native Vulkan,
D3D12, and Dawn. The GPU failures above are regression cases for the migration.
