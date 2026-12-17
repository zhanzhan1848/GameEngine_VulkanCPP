# SoftBody SB6 — 角色布料（C01–C02 CPU；C03 随 SB2-G）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` SB6。

## 前置

- SB5 V01/V02 SoftBody Soft body CI 绿（CPU 体积门禁）
- `PRIMAL_ENABLE_SOFT_BODY=ON`
- C03 完整签收依赖 `SB2-G`

## 用例

| ID | 方法要点 | SoftBody 签署门槛 |
|---|---|---|
| C01 | F6 独立 CPU 骨架参考；混合/IK/根运动/急转 | 固定点与骨架同一步 ≤2 mm；权重/逆绑定/骨骼映射正确；下摆滞后且无二次蒙皮 |
| C02 | 衣物点/面到球/胶囊代理有向距离 + 显示网格复查 | 代理最大穿入 ≤5 mm；>2 mm 不连续超过 2 步 |
| C03 | 传送/换装/去骨/停播重启/低帧追赶 + Player | 随 `SB2-G` |

## 进度

| ID | 状态 | 说明 |
|---|---|---|
| C01 | lite Soft body-proven on `bcaf6a97` | `soft_create_skinned_cloth` + `UnitSoftBodySkinnedC01` 附着≤2 mm + 下摆滞后 |
| C02 | lite Soft body-proven on `4c8cf076` | `UnitSoftBodySkinnedC02` 堆叠球≈胶囊代理有向距离；≤5 mm / >2 mm 连续≤2；画面复查随 SB2-G |
| C03 | not started | 随 SB2-G |
