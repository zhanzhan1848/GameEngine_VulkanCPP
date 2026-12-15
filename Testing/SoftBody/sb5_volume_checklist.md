# SoftBody SB5 — 体积柔体（V01–V02 CPU；V03 随 SB2-G）

对照 `Docs/2026-12-14-soft-body-simulation-plan.md` SB5。

## 前置

- SB4 SoftBody Soft body CI 绿（P01–P05 lite 已落地）
- `PRIMAL_ENABLE_SOFT_BODY=ON`

## 用例

| ID | 方法要点 | SoftBody 签署门槛 |
|---|---|---|
| V01 | F5 闭壳压力关/低/高；注入开口、反向面、零体积 | 有效段 V>0；膨胀随 nRT 增大；异常壳创建前拒绝；不用体积刚度冒充气压 |
| V02 | 四面体立方压缩释放；独立 `det/6` 跟踪 600 步 | 翻转=0；末 60 步总体积误差 ≤3%；最差单元 ≤10% |
| V03 | 双实例保存/搬包/跨端回放 + 碰撞 | 随 `SB2-G` |

## 进度

| ID | 状态 | 说明 |
|---|---|---|
| V01 | lite Soft body-proven on `0a2f28f5` | 闭壳门禁 + `pressure_nrt` 关/低/高膨胀序 + 开壳 create `bad_asset`；正式 nRT/V 曲线待签 |
| V02 | lite Soft body-proven on `3e38a57c`; formal defaults landed | `soft_create_tet_cube` + 独立 det/6；CI 默认 600 步 ≤3%/≤10%；待 Soft body 签 formal tip |
| V03 | not started | 随 SB2-G |
