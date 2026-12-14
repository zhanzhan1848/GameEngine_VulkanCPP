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

## Soft-body CI signed (SB1 gates)

### Tip `00918956e322f94f4917ec372df2d6f8ec313b58` (2026-12-15)

- Soft body SB1: success https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49344853828
- Soft body SB0: success https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49344853757
- PrimalEngine CI: Windows jobs still pending https://github.com/zhanzhan1848/GameEngine_VulkanCPP/actions/runs/49344853931
- Flaky: none on soft-body gates

## In progress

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

### SB2 — DeformationFrame (CPU) started

- Landed: `SoftBodyDeformFrame` + `UnitSoftBodyDeformFrame` (R01 lite: expand/AABB/normals/32B pack + SDF1 replay round-trip + synthetic bend)
- Goal remaining: sim→display welding map / F3 seam fixtures; formal R01 freezes; soft-body-sb2 workflow if split from SB1

## Not started

SB3, SB4, SB2-G, SB5, SB6, SB7
