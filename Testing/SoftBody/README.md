# SoftBody test kit

Implements stages from `Docs/2026-12-14-soft-body-simulation-plan.md`
(tracked copies live here because `/Docs/` is gitignored).

See [STATUS.md](STATUS.md) for signed stages and tip SHAs.

## Frozen pins

- Jolt submodule: `e77f175595e64cb44218cc9d9d56fc365ad0e36a` (v5.6.0)
- Units: metres, kilograms, seconds, radians, right-handed Y-up
- Fixed step: `h = 1/60 s`, seed `42`
- CMake gate: `PRIMAL_ENABLE_SOFT_BODY` (default **OFF**)

GPU / RHI device matrices are **deferred to SB2-G**.

## Regenerate fixtures

```bash
python3 Testing/SoftBody/generate_inputs.py
```

## Local SB0 gate

```bash
python3 -m unittest discover -s Testing/SoftBody -p 'test_*.py' -v
python3 Testing/SoftBody/check_dependency_boundary.py

cmake -S . -B Darwin/SB0-Metal -DCMAKE_BUILD_TYPE=Debug \
  -DPRIMAL_ISOLATED_OUTPUTS=ON -DENABLE_VULKAN=ON -DPRIMAL_ENABLE_SOFT_BODY=OFF
cmake --build Darwin/SB0-Metal --parallel 8 --target \
  TestSoftBodySb0 TestPhysicsSimulation TestPhysicsJoints TestPhysicsCharacter
ctest --test-dir Darwin/SB0-Metal -R '^(UnitSoftBodySb0|UnitPhysicsSimulation|UnitTestPhysicsJoints|UnitTestPhysicsCharacter)$' \
  --output-on-failure --no-tests=error
```

## Local SB1 cook / world (when enabled)

```bash
cmake -S . -B Darwin/SB1-Metal -DCMAKE_BUILD_TYPE=Debug \
  -DPRIMAL_ISOLATED_OUTPUTS=ON -DENABLE_VULKAN=ON -DPRIMAL_ENABLE_SOFT_BODY=ON
cmake --build Darwin/SB1-Metal --parallel 8 --target \
  TestSoftBodySb0 TestSoftBodyCook TestSoftBodyWorld
ctest --test-dir Darwin/SB1-Metal -R '^UnitSoftBody' --output-on-failure --no-tests=error
```

## Layout

| Path | Role |
|---|---|
| `STATUS.md` | Signed stages + CI evidence |
| `acceptance.json` | Case catalog (K/L/R/A/P/V/C/X) |
| `baseline_cpu_matrix.json` | Existing physics ctests + SB0 variants |
| `record_schema.json` | PSREC1 logical schema |
| `cloth_math.py` | Independent F0/F1/F2 mass & topology math |
| `reference_parse.py` | Independent JSON/binary parser + hash |
| `generate_inputs.py` | Writes `fixtures/` + `golden/` |
| `test_sb0_baseline.py` | Good packs pass; intentional corruption fails |
| `check_dependency_boundary.py` | Simulation soft sources must not include Graphics |
| `verify_editor_player.py` | SB3 A02–A04 lite: live `sim.soft.*` + optional Player; exits 2/`NOT_RUN` without evidence |
| `a05_precheck.md` | SB3 A05 无材质逻辑预检脚本与记录模板（正式材质签收随 SB2-G） |
| `a06_ux_checklist.md` | SB3 A06 Soft Body UX 可达/缩放/中文长名/时延记录模板 |
| `sb4_cpu_baseline.md` | SB4 P01–P05 CPU 基线/容量签署清单（GPU 随 SB2-G） |
| `UnitSoftBodyCpuBaseline` | SB4 P01 lite：空场 soft OFF / soft ON 无实例 step 计时（`PRIMAL_SOFT_P01_WARM` / `PRIMAL_SOFT_P01_SAMPLE`） |
| `UnitSoftBodyCpuP02` | SB4 P02 lite：4 布 static/replay/solve/full_cpu（`PRIMAL_SOFT_P02_WARM` / `PRIMAL_SOFT_P02_SAMPLE`） |
| `UnitSoftBodyCpuP03` | SB4 P03 lite：容量梯 1→4→16、密集接触、配额拒绝（`PRIMAL_SOFT_P03_WARM` / `SAMPLE` / `HIRES`） |
| `UnitSoftBodyCpuP04` | SB4 P04 lite：短 soak / pause / reset / 100× reload（`PRIMAL_SOFT_P04_SOAK` / `RELOADS`） |
| `check_sb4_evidence.py` | SB4 P05 lite：SoftBody CPU 证据汇总门禁（缺项 / software_device_stub 拦截） |
| `sb4_evidence_rollup.json` | SB4 P05 所需 ctest / acceptance / workflow 标记清单 |
| `sb5_volume_checklist.md` | SB5 V01–V03 体积柔体清单 |
| `UnitSoftBodyVolumeV01` | SB5 V01 lite：闭壳拓扑/体积创建前拒绝（开壳、反向、零体积） |
| `UnitSoftBodyVolumePressure` | SB5 V01 lite：`pressure_nrt` 关/低/高膨胀序 + 开壳 create 拒绝 |

## SB3 editor / Player (optional live)

```bash
# Editor must be running for full A02; without it the script reports NOT_RUN.
PRIMAL_OPEN_PROJECT=$PWD/projects_test/TestProject_01/TestProject_01.primal \
  Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia &
python3 Testing/SoftBody/verify_editor_player.py
python3 Testing/SoftBody/verify_editor_player.py --require-editor   # FAIL if no editor
python3 Testing/SoftBody/verify_editor_player.py --skip-player      # document undo only
python3 Testing/SoftBody/verify_editor_player.py --package-only     # softbody line + package layout
# Optional: PRIMAL_PLAYER=/path/to/PrimalPlayer for headless A03
```
