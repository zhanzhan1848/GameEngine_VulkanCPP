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

Remaining hardware coverage includes native Vulkan, D3D12 and Dawn. The
accepted compatibility checks cover initialization, finite output and
real presentation source. Full A/B timing windows, additional camera and
resize workloads, and device-specific release budgets require separate
evidence.
