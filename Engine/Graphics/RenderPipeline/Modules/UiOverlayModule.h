#pragma once
// runtime-ui S1：ACES ToneMapping 之后的极薄 UI 叠绘模块（平台无关接口）。
// 具体 RHI Pass 实现按后端逐步接通；本头文件冻结模块契约。
#include "UI/UiDrawList.h"
#include "UI/UiFontAtlas.h"

#include <cstdint>

namespace primal::graphics
{
    /// 将 UiDrawList 上传并绘制到当前后处理输出之上。
    /// S1：提供 CPU 侧准备与模块挂钩点；各 RHI 后端在对应 *UiOverlayPass 中消费。
    class UiOverlayModule
    {
    public:
        void SetDrawList(const ui::UiDrawList* list) { draw_list_ = list; }
        void SetFontAtlas(const ui::UiFontAtlas* atlas) { atlas_ = atlas; }
        const ui::UiDrawList* DrawList() const { return draw_list_; }
        const ui::UiFontAtlas* FontAtlas() const { return atlas_; }

        /// 记录视口（物理像素）；Pass 创建 pipeline 时使用。
        void SetViewport(std::uint32_t width, std::uint32_t height)
        {
            width_ = width > 0 ? width : 1;
            height_ = height > 0 ? height : 1;
        }
        std::uint32_t Width() const { return width_; }
        std::uint32_t Height() const { return height_; }

        bool HasContent() const
        {
            return draw_list_ && !draw_list_->Commands().empty();
        }

    private:
        const ui::UiDrawList* draw_list_ = nullptr;
        const ui::UiFontAtlas* atlas_ = nullptr;
        std::uint32_t width_ = 1;
        std::uint32_t height_ = 1;
    };
}
