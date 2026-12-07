#pragma once
#include "UiDocument.h"
#include "UiLayoutEngine.h"
#include <string>
#include <unordered_map>

namespace primal::ui
{
    enum class UiPointerPhase : std::uint8_t { Move, Down, Up };

    struct UiPointerEvent
    {
        UiPointerPhase phase = UiPointerPhase::Move;
        Vec2 pos{};             ///< 物理像素，左上原点
        int button = 0;         ///< 0=left
    };

    struct UiWidgetState
    {
        bool hovered = false;
        bool pressed = false;
        bool disabled = false;
        float value = 0.f;      ///< Slider / ProgressBar
    };

    struct UiInputResult
    {
        bool consumed = false;          ///< true → 不得穿透到 3D 相机/玩法
        UiNodeId hitId;
        UiNodeId clickedId;             ///< Down→Up 同一控件时置位
        std::vector<UiDiagnostic> diagnostics;
    };

    class UiInputRouter
    {
    public:
        void Reset();
        void SyncDisabled(const UiDocument& doc);

        /// 命中测试：从前序 order 末尾向前找最深可见交互节点。
        UiNodeId HitTest(const UiDocument& doc, const UiLayoutResult& layout, Vec2 pos) const;

        UiInputResult Process(const UiDocument& doc, const UiLayoutResult& layout,
                              const UiPointerEvent& ev);

        const UiWidgetState* State(const UiNodeId& id) const;
        UiWidgetState& MutableState(const UiNodeId& id);

    private:
        static bool IsInteractive(UiNodeType t);
        std::unordered_map<UiNodeId, UiWidgetState> states_;
        UiNodeId pressed_id_;
        UiNodeId hover_id_;
    };
}
