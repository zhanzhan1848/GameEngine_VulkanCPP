# SoftBody SB4 — CPU 基线与容量（P01–P05）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` SB4。本清单只覆盖 **无渲染物理 / CPU 展开**；GPU 上传、完整帧与四端 RHI 随 SB2-G 补签。

## 前置

- SoftBody Soft body CI（`soft-body.yml`）绿
- `PRIMAL_ENABLE_SOFT_BODY=ON` 本地/CI 树
- Release 关回读与验证层做计时；Debug 仅用于功能

## 用例

| ID | 方法要点 | SoftBody CPU 签署门槛 |
|---|---|---|
| P01 | 关扩展 vs 编入无实例；预热 120 / 采样 1200；A–B–B–A ×3 | 空场额外求解=0；无实例主线程 p95 增量候选 ≤0.1 ms |
| P02 | 静态 / 仅回放 / 仅求解 / 完整运行（无渲染） | 4 布物理增量 p95 ≤2 ms/步；CPU 展开+打包 ≤1 ms/显示帧 |
| P03 | 1→4→16 布；65×65 / 129×129；密集接触 | 容量=实机预算内最高已测档；超额 BudgetExceeded 或批准低模；禁止静默减步 |
| P04 | ≥30 min 连续；暂停/传送/调窗/重建；100×装卸；ASan/UBSan | 零崩溃/死锁/非有限数；实例/订阅/租约/CPU 内存回基线 |
| P05 | 构建/测试/后端/窗口/编辑器/回退证据汇总 | SoftBody 子范围缺项拦截；原物理回归无新增失败 |

## 产出

- `Testing/SoftBody/baseline_cpu_matrix.json` 更新（或旁路矩阵文件）
- 每案 raw 计时与机器标签；失败时间码
- STATUS：SB4 Soft body PASS tip + SoftBody-only push

## 进度

| ID | 状态 | 说明 |
|---|---|---|
| P01 | lite landed | `UnitSoftBodyCpuBaseline`；CI warm120/sample300；正式 A–B–B–A×3 / p95Δ≤0.1 ms 待签 |
| P02 | lite landed | `UnitSoftBodyCpuP02`：4×9×9 布 static_capture / replay_only / solve_only / full_cpu；正式 Release p95 待签 |
| P03 | lite landed | `UnitSoftBodyCpuP03`：1→4→16 / dense contact / `quota_exceeded`；`PRIMAL_SOFT_P03_HIRES` 开 65/129；正式预算档待签 |
| P04 | lite landed | `UnitSoftBodyCpuP04`：短 soak / pause / reset / 100× reload；正式 ≥30 min + ASan/UBSan 待签 |
| P05 | lite landed | `check_sb4_evidence.py` + `sb4_evidence_rollup.json`：缺项/软件设备 stub 拦截；正式候选+全端随 SB2-G |

## 非目标（本阶段）

- GPU 上传/绘制、完整 60 Hz 帧、四端 RHI（SB2-G）
- A05 三人正式预检执行、A06 人工时延矩阵执行
- A01 DLL / A03 live Player（Metal toolchain 仍阻塞本地）
