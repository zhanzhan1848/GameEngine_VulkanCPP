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
// Headless / CI：同上写 PNG（RGBA8）；供 editor.diff / Gate A 对账。返回 1=成功。
EDITOR_INTERFACE std::uint32_t UiDumpSoftwareRasterPng(const char* png_path);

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

// ---- S2 焦点 / TextInput / 手柄预留 -----------------------------------------
// dir: 0=Next 1=Prev 2=Left 3=Right 4=Up 5=Down。返回 1=已移动焦点。
EDITOR_INTERFACE std::uint32_t UiMoveFocus(std::uint32_t dir);
EDITOR_INTERFACE void UiSetFocus(const char* node_id);
EDITOR_INTERFACE void UiClearFocus(void);
// 写入当前焦点 id；返回长度（无焦点=0）。
EDITOR_INTERFACE std::uint32_t UiFocusedId(char* dst, std::uint32_t capacity);
// IME/键盘提交码点（BMP）；返回 1=已写入 TextInput。
EDITOR_INTERFACE std::uint32_t UiProcessTextInput(std::uint32_t codepoint);
EDITOR_INTERFACE std::uint32_t UiProcessBackspace(void);
// 手柄轴死区→焦点方向；返回 1=已移动。
EDITOR_INTERFACE std::uint32_t UiMoveFocusGamepad(float axis_x, float axis_y);

// ---- S3 主题 / 组件库 -----------------------------------------------------------------
EDITOR_INTERFACE std::uint32_t UiLoadThemeFile(const char* path);
EDITOR_INTERFACE void UiClearTheme(void);
EDITOR_INTERFACE std::uint32_t UiLoadComponentLibraryFile(const char* path);
EDITOR_INTERFACE void UiClearComponentLibrary(void);

// ---- Image / NineSlice 搜索根（相对 image 路径）--------------------------------
// 追加搜索根目录；空路径忽略。返回 1=已追加。
EDITOR_INTERFACE std::uint32_t UiAddImageSearchRoot(const char* path);

// ---- S3 Designer 预览 -----------------------------------------------------------------
// 软件栅格到调用方缓冲（RGBA8 row-major）。capacity 为字节数；过小返回 0。
// 成功写入 *out_w/*out_h 并返回 1。需先 UiLayout。
EDITOR_INTERFACE std::uint32_t UiCopyRasterRgba(std::uint8_t* dst, std::uint32_t capacity,
                                                std::uint32_t* out_w, std::uint32_t* out_h);
// 查询节点布局矩形（物理像素，左上原点）。返回 1=命中。
EDITOR_INTERFACE std::uint32_t UiGetNodeRect(const char* node_id,
                                             float* out_x, float* out_y,
                                             float* out_w, float* out_h);
// 命中测试：返回最上层节点 id 长度；未命中返回 0。
EDITOR_INTERFACE std::uint32_t UiHitTest(float x_px, float y_px, char* dst, std::uint32_t capacity);

// The viewport Play document is separate from the Designer/standalone document.
EDITOR_INTERFACE std::uint32_t UiPlayLoadDocumentJson(const char* utf8_json);
EDITOR_INTERFACE std::uint32_t UiPlayLoadDocumentFile(const char* path);
EDITOR_INTERFACE void UiPlayUnloadDocument(void);
EDITOR_INTERFACE void UiPlaySetBinding(const char* path, const char* utf8_value);
EDITOR_INTERFACE void UiPlayLayout(std::uint32_t width_px, std::uint32_t height_px, float content_scale);
EDITOR_INTERFACE std::uint32_t UiPlayPushOverlay(void);
// Physical viewport pixels. Phase 0=move, 1=left down, 2=left up. Returns whether the HUD consumed the input.
EDITOR_INTERFACE std::uint32_t UiPlayProcessPointer(float x, float y, std::uint32_t phase,
                                                    char* clicked, std::uint32_t capacity);

#ifdef __cplusplus
}
#endif
