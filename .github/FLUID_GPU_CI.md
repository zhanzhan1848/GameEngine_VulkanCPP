# Fluid CPU and GPU comparisons

Pushes to `dev` that touch the workflow, fluid implementation, test or graphics dependencies trigger the comparison. Each matrix job builds and runs the same commit. The Windows GPU runner restores the commit and its pinned native dependencies from a one-day Actions artifact. New pushes supersede older fluid runs on that machine. Once the workflow is on the default branch, it also checks `dev` at 20:30 UTC daily and accepts a manual ref and frame count in Actions.

| Runner | Default backends | Frames per scene | Adapter requirement |
| --- | --- | ---: | --- |
| Windows, existing BVH runner | D3D12 and Vulkan | 65 | Hardware |
| macOS 15, GitHub-hosted | Metal | 65 | Hardware or virtual, identified in report |
| Ubuntu 24.04, GitHub-hosted | Vulkan via Mesa lavapipe | 3 | Software |

Set repository variable `FLUID_LINUX_GPU_RUNNER` to a dedicated Linux runner label for the 65-frame hardware comparison. Provide the Vulkan driver, SDK including glslangValidator and spirv-val, CMake, a C++20 compiler, Python 3, zlib and X11 headers. `FLUID_MACOS_RUNNER` selects a dedicated hardware Mac with Xcode and Metal compiler tools. Set `FLUID_MACOS_BACKENDS` on that runner to a space-separated list, for example `Metal Vulkan Dawn`. Vulkan requires a working MoltenVK SDK. Dawn uses the checkout's pinned native revision. The Windows machine uses the toolchain described in [Windows runner setup](RUNNER_SETUP_WINDOWS.md).

The job first runs the CPU gas, liquid and ocean mesh input-validation tests. The native fixture then compares water release, three explosion presets, fountain, ocean, two-way sphere coupling and dam break. The job summary lists accuracy and P50/P95 time per scene. Timings include synchronization and readback. Compare timing trends within the same backend, adapter and frame count. Artifacts retain build logs, the native output, CSV measurements, and JSON with the commit, executable hash, runner and adapter for 30 days. Missing scenes, invalid data, an unexpected adapter or a failed native tolerance check fail the job.
