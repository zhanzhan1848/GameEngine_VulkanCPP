# SoftBody stage status

Tracked copy of progress against `Docs/2026-12-14-soft-body-simulation-plan.md`
(`/Docs/` is gitignored).

## Signed

### SB0 — PASS (2026-12-14)

- tip: `5c85f75e5eae8766548bd3f624ad227fac83c6ec`
- Soft body SB0 CI: https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49320314144
- Main `ci.yml`: https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49320314419
- Delivered: `PRIMAL_ENABLE_SOFT_BODY` (default OFF), `soft_capabilities()`, PSREC1 fixtures/validator, `UnitSoftBodySb0`, ubuntu workflow
- Flaky: none (earlier reds were real Linux Vulkan/`ENABLE_VULKAN` alignment fixes)

## Soft-body CI signed (SB1/SB2 gates)

### Tip `b8c99ccef698c68dc3271e0fa26b0cb2cf24d6fe` (2026-12-15) — FULL PASS

- Soft body SB1: success https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49382363542
- Soft body SB0: success https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49382363955
- PrimalEngine CI: success https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49382363763
- Flaky: none on soft-body gates; CLI Framework succeeded on this tip
- Includes: live `soft_deform_capture_cloth` + prior R01/seam work

### Prior tip `b4b467903091d63d8eb66f312062c89189410490`

- Soft body SB0/SB1 success; PrimalEngine cancelled by supersede (expected)

## In progress

### SB3 — ABI / C# (started)

- Landed (A01 lite):
  - `Engine/Simulation/SoftBodyAbiV1.h` — Caps 40 B / State 64 B / Desc 72 B / ClothGrid 56 B size+offset locks
  - EngineDLL `PhysicsSoftGetCapsV1` / `LoadClothGridV1` / `ReleaseAssetV1` / `CreateV1` / `GetStateV1` / `CopyPositionsV1` / `RemoveV1` / `ResetV1` / `SetWindWorldMpsV1`
  - C# `PrimalEditor_Avalonia/Native/SoftBodyNative.cs` + `SoftBodyAbiV1Tests` (5 facts)
  - `UnitSoftBodyAbi` in soft-body-sb1.yml
- Local (not pushed; waiting soft-body CI on tip `b4d84470`):
  - `sim.soft.capabilities` / `add` / `remove` / `status` / `reset` + schema snapshot
  - `SoftBodyComponent` + Serializer/registry/`SoftBodySerializerTests`
  - SceneRuntimeSynchronizer soft materialize on Sync/SyncEntity/`sim.play`
- Local Player: `softbody` runtime line + parse/create/`any_physics` (soft-only scenes run physics)
- Remaining: push after CI PASS; formal A01 DLL Create; A02–A06 full; Engine ComponentTraits SoftBody bit

### SB1 — physics kernel (soft-body CI green; freezes open)

- Landed:
  - `SoftBodyCook` + `UnitSoftBodyCook` (K01)
  - `SoftBodyRuntime` create/remove/reset/wind/copy_positions + `kSoftBody` layer
  - `quota_exceeded` on `max_instances` / `max_vertices`
  - `UnitSoftBodyWorld` (K02/K03 lite + K04 wind polarity + K05 net catches ball lite + K06 soft contacts lite)
  - `soft_drain_contacts` via Jolt `SoftBodyContactListener` (rigid `drain_contacts` unchanged)
  - `UnitSoftBodyLifecycle` (L01 reset/stale + L02 buffer/invalid/quota + L03 empty soft field + K07 ray excludes soft)
  - legacy `raycast` ObjectLayerFilter skips `kSoftBody`
  - `UnitSoftBodyClock` (K08) + `UnitSoftBodyThreads` (K09 lite)
  - workflow `.github/workflows/soft-body-sb1.yml`
- Remaining for formal SB1 exit: full numeric freezes (K02 ≤2 mm, K03 ≤0.1 mm anchors) and formal calibration curves

### SB2 — DeformationFrame (CPU) in progress

- Landed: `SoftBodyDeformFrame` + `UnitSoftBodyDeformFrame` (R01 lite: expand/AABB/normals/32B pack + SDF1 replay + synthetic bend + UV seam weld map + `soft_deform_capture_cloth`)
- Soft-body + PrimalEngine FULL PASS on tip `b8c99cce`
- Goal remaining: formal R01 freezes / richer F3 fixtures; optional soft-body-sb2 workflow split

## Not started

SB4, SB2-G, SB5, SB6, SB7
