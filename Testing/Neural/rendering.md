# Neural rendering compatibility

The public CI suite compiles the Neural SPIR-V entry points and validates the
optional loader with a synthetic shim on supported hosts and explicit
unavailability on Windows and Linux. Build the isolated public suite with
`-DPRIMAL_TEST_NEURAL_MLX=ON`. The engine integration tests use local model
payloads where their use is authorized.

## Device validation

On Apple M4 Pro, MoltenVK 1.4.1 and native Metal, Release builds used separate
artifact directories. Use `DLSS_GATE_OUTPUT_DIR` for a fresh device log and
dump directory on each invocation. `DLSS_GATE_MANUAL=1` lets the caller
enable individual effects, and `PRIMAL_TEST_NEURAL_PRESENT_TRACE=1` records
the physical source selected at FinalBlit.

| Check | Local execution |
| --- | --- |
| Native Metal | The Sponza window rendered 150 frames with the Neural effects disabled. |
| Vulkan Debug | A 1280×720 split was compared at 153 points. Maximum errors were 0.000487 for reconstruction and 0.000484 for the reference side. |
| Vulkan Capture | A four-frame take recorded source frames 2–5 and the SPGI signal identity. The previous dataset reader accepted all five planes. |
| Denoise | The MoltenVK kernel ran without Vulkan validation errors. The native Metal kernel completed after moving the pipeline bind after encoder-ending texture transitions. Native Metal MLX uploaded more than 90 results from recycled, fence-completed slots. |
| Vulkan NR | The real MLX model inferred and uploaded 24 results in both 150-frame runs. |
| Vulkan FG | The hidden run consumed uploads while keeping ToneMapping as the FinalBlit source. The visible run used the FG texture for 146 draws. Both runs produced finite output. |

The scripted 425-frame MoltenVK camera run used the FG output on 417 draws.
FinalBlit used ToneMapping for four draws after the cut, then resumed FG.
All six post-cut 1280×720 captures were readable and no Vulkan validation errors
were reported. To repeat this run, enable `SPONZA_CAM_SCRIPT` and
`PRIMAL_TEST_NEURAL_PRESENT_TRACE` with `DLSS_MAX_FRAMES=425`,
`DLSS_GATE_MANUAL=1` and the authorized NR/FG package.

The `DLSS_GATE_RESIZE=1` run changed the drawable twice at frames 25 and 55.
Both changes presented ToneMapping while the new FG history filled. The run
completed all 105 draws, 93 sourced from FG, with zero Vulkan validation errors.
The resize path waits for submitted GPU work before reallocating its resources.
Deferred destruction runs at frame boundaries, after the active command buffer
has finished recording. `verify_render_resize.py --binary <test-binary>
--output <new-directory>` checks the presentation source and Vulkan validation
log using the locally configured NR and FG weights.

On the same device, three interleaved 85-frame processes with NR/FG disabled
had a median wall time of 7.65 s. The median was 13.40 s with both enabled.
These short timings include process startup and report the cost of enabling
the features together. Production release comparisons require equivalent
enabled configurations, per-frame timing windows and explicit device budgets.
Remaining compatibility coverage includes per-module dual execution and
device-specific rendering qualification on native Vulkan, D3D12 and Dawn.
