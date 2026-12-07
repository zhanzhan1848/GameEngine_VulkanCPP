#pragma once
#include "UiDocument.h"
#include "UiDrawList.h"
#include "UiFontAtlas.h"
#include "UiInput.h"
#include "UiLayoutEngine.h"

#include <string>
#include <string_view>
#include <vector>

namespace primal::ui
{
    class UiRuntime
    {
    public:
        bool LoadDocumentJson(std::string_view json, std::string& error);
        bool LoadDocument(UiDocument doc, std::string& error);

        UiFontAtlas& Fonts() { return fonts_; }
        const UiDocument& Document() const { return doc_; }
        const UiLayoutResult& LastLayout() const { return layout_; }
        const UiDrawList& DrawList() const { return draw_; }
        const std::vector<UiDiagnostic>& Diagnostics() const { return diags_; }
        UiInputRouter& Input() { return input_; }

        /// 布局 + 生成绘制指令。viewport 为物理像素。
        void LayoutAndBuild(const UiLayoutViewport& vp);

        /// 处理指针；返回是否消费（拦截 3D）。
        bool ProcessPointer(const UiPointerEvent& ev);

        /// 最近一次点击的按钮 id（消费后清空）。
        UiNodeId ConsumeClicked();

    private:
        void BuildDrawForNode(const UiNode& node);

        UiDocument doc_{};
        UiFontAtlas fonts_;
        UiLayoutResult layout_;
        UiDrawList draw_;
        UiInputRouter input_;
        std::vector<UiDiagnostic> diags_;
        UiNodeId pending_click_;
        UiLayoutViewport last_vp_{};
    };
}
