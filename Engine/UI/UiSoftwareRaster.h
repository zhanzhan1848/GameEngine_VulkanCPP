#pragma once
// Headless / CI 用：把 UiDrawList 的 Rect/Line 命令栅格化到 RGBA8（无 GPU）。
// 用于 S1-D01 代理取证与布局可视化；字形/图片可后续扩展采样图集。
#include "UiDrawList.h"
#include <cstdint>
#include <vector>

namespace primal::ui
{
    class UiFontAtlas;

    struct UiSoftwareImage
    {
        int width = 0;
        int height = 0;
        std::vector<std::uint8_t> rgba; // row-major RGBA8
    };

    /// 将 draw list 中的实心矩形/线/字形栅格化到 image（先 Clear 为 clearRgba）。
    /// 若提供 fonts，TextGlyph 命令会采样字形图集 alpha；否则退化为纯色占位矩形。
    void RasterizeUiDrawList(const UiDrawList& list, UiSoftwareImage& image,
                             std::uint32_t clearRgba = 0x00000000u,
                             const UiFontAtlas* fonts = nullptr);

    /// 写出未压缩 TGA（BGRA 翻转），失败返回 false。
    bool WriteTga(const char* path, const UiSoftwareImage& image);

    /// 写出 PNG（RGBA8），失败返回 false。供 Player/CI 与 editor.diff 对账。
    bool WritePng(const char* path, const UiSoftwareImage& image);
}
