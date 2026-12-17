# SoftBody A05 — 无材质逻辑预检（SB3）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` A05。本清单只覆盖 **无材质 / 线框与 CLI 诊断** 的配置与 Player 逻辑预检；**不得**以此代签带真实材质的正式视觉可用性（正式签收随 SB2-G / R08）。

## 硬边界

- 主任务：≤10 次有意操作、≤15 分钟
- 坏挂点修复：≤5 次操作
- 禁止依赖内部 ID、口头提示或改引擎源码
- 证据：视频或屏幕录制 + 操作计数 + 返工次数；失败保留时间码

## 预备（不计入主任务操作）

1. 打开含 SoftBody 的工程；确认 Properties 有 Soft Body 区段，或 CLI `sim.soft.capabilities` 可用。
2. 预备两个预设：`hanging_sheet`、`catch_net`（`sim.soft.add` / 检查器）。
3. 若有独立 Player 包，记下导出目录；无二进制时只做编辑器侧逻辑预检并记 `NOT_RUN` 缺 Player。

## 主任务脚本（每人一次）

| # | 动作 | 期望 |
|---|---|---|
| 1 | 从空实体添加 SoftBody（预设 `hanging_sheet`） | `sim.soft.status`：`configured:true`；拓扑合法 |
| 2 | 打开检查器 / `sim.soft.status` 看诊断字段 | 可见 `fallback_policy` / `runtime_mode` / `realtime_solve`；未物化时 `realtime_solve:false` |
| 3 | `sim.soft.set` 调风或阻尼，再 undo | 单条 Undo；字段回退 |
| 4 | 导出 / 打包场景（或 `verify_editor_player.py --package-only`） | 包含 `softbody` 行与显式 `soft_fallback`；坏拓扑不覆盖旧包 |
| 5 | 独立 Player 或 SIM 步进（有二进制则跑） | 解算步进增加或显式 fallback 标记；无“假 live 成功” |
| 6 | 换成第二块布：移除后 `sim.soft.add` `catch_net` | 新预设字段生效；实例不串 GUID |
| 7 | 制造坏挂点/坏拓扑（如 `nx=1`）再修复 | ≤5 次操作恢复合法拓扑；错误指出对象/原因/修复动作 |
| 8 | 保存 → 关闭场景 → 重开 | SoftBody 字段与 FallbackPolicy 仍在 |
| 9 | Prefab 实例化含 SoftBody 的实体（若 UI 可达） | FallbackPolicy 等字段保留（见 `PrefabRoundTripTests`） |
| 10 | 清理：移除 SoftBody / 撤销 | 无残留配置；`configured:false` |

超过 10 次有意操作或 15 分钟 → 记 FAIL 与卡点（哪一步、缺什么表面信息）。

## CLI 速查（与 UI 同路径）

```bash
./scripts/primal.sh editor.ping
./scripts/primal.sh sim.soft.capabilities
./scripts/primal.sh sim.soft.add '{"entityGuid":"<guid>","preset":"hanging_sheet"}'
./scripts/primal.sh sim.soft.set '{"entityGuid":"<guid>","fallbackPolicy":2}'
./scripts/primal.sh sim.soft.status '{"entityGuid":"<guid>"}'
./scripts/primal.sh editor.undo '{}'
python3 Testing/SoftBody/verify_editor_player.py --package-only
```

## 记录模板

```text
tester:
date:
tip_sha:
main_ops_count:   /10
elapsed_min:      /15
fix_ops_count:   /5
player_binary: yes|no|NOT_RUN
material_viewport: none (SB3 precheck only)
pass_logic_precheck: yes|no
blockers:
video_or_notes:
```

## 与 acceptance.json

- `A05.status` 在三人逻辑预检完成前保持 `NOT_RUN` / 更新 notes
- `deferred_graphics_followup: SB2-G` 不变；带材质正式签收另开
