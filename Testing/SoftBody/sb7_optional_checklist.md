# SoftBody SB7 — 可选增强（X01 CPU；X02–X04 多依赖 SB2-G）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` SB7。各项独立立项验收。

## 用例

| ID | 方法要点 | SoftBody 签署门槛 |
|---|---|---|
| X01 | 绳/杆悬链、受扭、释放夹具 | 端点、长度、角度、刚柔碰撞与生成表面；物理误差预算独立冻结 |
| X02 | 普通 vs GPU-driven + 阴影/GI | 随 `SB2-G` |
| X03 | 固定相机/布时域 | 随 `SB2-G` |
| X04 | GPU 求解/自碰 | 随设备剖析 / `SB2-G` |

## 进度

| ID | 状态 | 说明 |
|---|---|---|
| X01 | lite Soft body-proven on `af9397b8` | `soft_create_rope` + `UnitSoftBodyRopeX01` 悬链长度/端点 + 释放触地 |
| X02–X04 | not started | 图形/设备依赖项 |
