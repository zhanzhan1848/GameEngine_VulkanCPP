#pragma once
// runtime-ui S1/S2：Engine/UI 运行时 C ABI（Player / 编辑器预览共用）。
// 纪律：只增不改；失败原因走 stderr。

#include "Common.h"

#include <cstdint>

#ifdef __cplusplus
extern "C" {
#endif

// 从 JSON 字符串 / 文件加载 .pui.json（schemaVersion ≤ 2）。返回 1=成功。
EDITOR_INTERFACE std::uint32_t UiLoadDocumentJson(const char* utf8_json);
EDITOR_INTERFACE std::uint32_t UiLoadDocumentFile(const char* path);
EDITOR_INTERFACE void UiUnloadDocument(void);
EDITOR_INTERFACE std::uint32_t UiHasDocument(void);

// 物理像素视口 + contentScale；内部布局并生成 UiDrawList。
EDITOR_INTERFACE void UiLayout(std::uint32_t width_px, std::uint32_t height_px, float content_scale);

// 指针：phase 0=Move 1=Down 2=Up；坐标为物理像素（左上原点）。
// 返回 1=消费（调用方须拦截 3D 视角/玩法）。
EDITOR_INTERFACE std::uint32_t UiProcessPointer(float x_px, float y_px, std::uint32_t phase, std::uint32_t button);

// 最近一次点击的按钮 id（消费后清空）；写入 dst，返回写入长度（不含 NUL）；无点击返回 0。
EDITOR_INTERFACE std::uint32_t UiConsumeClicked(char* dst, std::uint32_t capacity);

// 将当前 DrawList/FontAtlas 推到 StandardRenderPipeline 的 UiOverlayModule（下一帧叠绘）。
EDITOR_INTERFACE std::uint32_t UiPushOverlay(void);

// Headless / CI：软件栅格化当前 DrawList 并写 TGA；返回 1=成功。
EDITOR_INTERFACE std::uint32_t UiDumpSoftwareRaster(const char* tga_path);

// ---- S2 绑定 / 事件 -----------------------------------------------------------------
// 写入点分路径叶值（创建中间表）；触发绑定脏标。返回 1=已写入。
EDITOR_INTERFACE std::uint32_t UiSetBindingValue(const char* path, const char* utf8_value);
EDITOR_INTERFACE void UiClearBindings(void);

// 消费一个 UI 事件：写入 type（如 "click"）与 node id；返回 1=有事件。
EDITOR_INTERFACE std::uint32_t UiConsumeEvent(char* type_dst, std::uint32_t type_cap,
                                              char* id_dst, std::uint32_t id_cap);

// 遥测：全量布局次数 / 绘制次数（脏标跳过布局时 layout 不增）。
EDITOR_INTERFACE std::uint64_t UiLayoutPassCount(void);
EDITOR_INTERFACE std::uint64_t UiDrawPassCount(void);

// ---- S2 WorldAnchor / Chart -------------------------------------------------
// viewProj：列主序 16 float。返回 1=已设置。
EDITOR_INTERFACE std::uint32_t UiSetViewProjection(const float* view_proj_16);
EDITOR_INTERFACE std::uint32_t UiSetWorldAnchorPose(const char* node_id,
                                                    float world_x, float world_y, float world_z,
                                                    float distance);
EDITOR_INTERFACE void UiClearWorldAnchors(void);
EDITOR_INTERFACE std::uint32_t UiSetChartSamples(const char* node_id, const float* samples,
                                                 std::uint32_t count);

#ifdef __cplusplus
}
#endif
