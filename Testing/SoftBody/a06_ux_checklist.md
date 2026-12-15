# SoftBody A06 — UX 可达与响应清单（SB3）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` A06。测量 Soft Body 必需操作在编辑器表面的可达性与反馈时延；**不**用本清单代签材质视口或 A05 三人正式预检。

## 环境矩阵

| 变量 | 取值 |
|---|---|
| 逻辑工作区 | 900×600 |
| UI 缩放 | 100% / 150% / 200% |
| 实体名 | 中文长名（≥32 字，含标点） |
| 每类操作重复 | ≥20 次 |

## 必需操作（须可达）

1. 选中实体 → Properties「Soft Body」区段可见  
2. 添加 SoftBody（UI 或与 UI 同路径的 `sim.soft.add`）  
3. 切换预设 `hanging_sheet` / `catch_net`  
4. 编辑阻尼 / 摩擦 / 迭代 / 风 / 网格 `Nx`·`Ny`  
5. 撤销 / 重做（单条 Undo）  
6. 保存场景并重开后 SoftBody 仍在  
7. 非法拓扑（如 `Nx=1`）时错误可读（对象 / 原因 / 修复）  
8. 移除 SoftBody  

键盘：Tab/快捷键能否进入 Soft Body 字段；焦点不丢到视口黑洞。

## 时延门槛（有意操作起算）

| 类别 | p95 |
|---|---|
| 普通操作（改字段、切预设、选中） | ≤200 ms |
| 任务反馈（status/配置生效提示、错误气泡） | ≤500 ms |
| 取消请求反馈（关闭对话框 / 中止导出） | ≤1 s |

另列：**安装等待**、**解算/物化计算等待**（不计入上表普通操作 p95）。

## 加载 / 失败态

- 无 SoftBody 能力 / caps 不可用：表面有明确不可用说明，不静默空区  
- 坏拓扑拒绝：不覆盖旧包；错误可操作  
- 未物化：`runtime_mode` 非 live 且 `realtime_solve=false`（CLI `sim.soft.status` 可作对照）

## 记录模板

```text
tester:
date:
tip_sha:
scale: 100|150|200
entity_name_zh:
ops_per_class:   /20
p95_ordinary_ms:
p95_feedback_ms:
p95_cancel_ms:
install_wait_s:
solve_wait_s:
reachability_fail_steps:
keyboard_focus_ok: yes|no
pass_a06: yes|no|PARTIAL
notes:
```

## 自动化辅助（非完整 A06）

```bash
# 文档路径可达性（无缩放/时延）
./scripts/primal.sh sim.soft.add '{"entityGuid":"<guid>","preset":"hanging_sheet"}'
./scripts/primal.sh sim.soft.set '{"entityGuid":"<guid>","dampingPerS":0.2}'
./scripts/primal.sh sim.soft.status '{"entityGuid":"<guid>"}'
./scripts/primal.sh editor.undo '{}'
```

完整 A06 仍需人工在 900×600 + 缩放矩阵下计时与焦点检查。
