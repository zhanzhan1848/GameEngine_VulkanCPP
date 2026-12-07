#include "UiInput.h"

#include <cstdlib>

namespace primal::ui
{
    void UiInputRouter::Reset()
    {
        states_.clear();
        pressed_id_.clear();
        hover_id_.clear();
    }

    void UiInputRouter::SyncDisabled(const UiDocument& doc)
    {
        ForEachNode(doc.root, [&](const UiNode& n) {
            bool disabled = false;
            const std::string& en = n.Prop("enabled", "true");
            bool b = true;
            if (ParseUiBool(en, b)) disabled = !b;
            MutableState(n.id).disabled = disabled;
        });
    }

    bool UiInputRouter::IsInteractive(UiNodeType t)
    {
        return t == UiNodeType::Button || t == UiNodeType::Slider;
    }

    UiNodeId UiInputRouter::HitTest(const UiDocument& doc, const UiLayoutResult& layout, Vec2 pos) const
    {
        // 从后向前（后绘制 = 更上层）
        for (auto it = layout.order.rbegin(); it != layout.order.rend(); ++it)
        {
            const UiNodeId& id = *it;
            auto rectIt = layout.rects.find(id);
            if (rectIt == layout.rects.end()) continue;
            if (!rectIt->second.Contains(pos)) continue;

            // 查找节点类型
            const UiNode* found = nullptr;
            ForEachNode(doc.root, [&](const UiNode& n) {
                if (!found && n.id == id) found = &n;
            });
            if (!found || !found->layout.visible) continue;
            if (!IsInteractive(found->type)) continue;
            auto st = states_.find(id);
            if (st != states_.end() && st->second.disabled) continue;
            return id;
        }
        return {};
    }

    UiWidgetState& UiInputRouter::MutableState(const UiNodeId& id)
    {
        return states_[id];
    }

    const UiWidgetState* UiInputRouter::State(const UiNodeId& id) const
    {
        auto it = states_.find(id);
        return it == states_.end() ? nullptr : &it->second;
    }

    UiInputResult UiInputRouter::Process(const UiDocument& doc, const UiLayoutResult& layout,
                                         const UiPointerEvent& ev)
    {
        UiInputResult result;
        SyncDisabled(doc);

        // 清 hover
        if (!hover_id_.empty())
        {
            MutableState(hover_id_).hovered = false;
            hover_id_.clear();
        }

        const UiNodeId hit = HitTest(doc, layout, ev.pos);
        if (!hit.empty())
        {
            MutableState(hit).hovered = true;
            hover_id_ = hit;
            result.hitId = hit;
            result.consumed = true; // 命中交互控件即消费，禁止穿透
        }

        if (ev.phase == UiPointerPhase::Down && ev.button == 0)
        {
            if (!hit.empty())
            {
                pressed_id_ = hit;
                MutableState(hit).pressed = true;
                result.consumed = true;

                // Slider：按 x 比例写 value
                const UiNode* node = nullptr;
                ForEachNode(doc.root, [&](const UiNode& n) {
                    if (!node && n.id == hit) node = &n;
                });
                if (node && node->type == UiNodeType::Slider)
                {
                    auto rectIt = layout.rects.find(hit);
                    if (rectIt != layout.rects.end() && rectIt->second.w > 0.f)
                    {
                        float t = (ev.pos.x - rectIt->second.x) / rectIt->second.w;
                        if (t < 0.f) t = 0.f;
                        if (t > 1.f) t = 1.f;
                        float minV = 0.f, maxV = 1.f;
                        ParseUiFloat(node->Prop("min", "0"), minV);
                        ParseUiFloat(node->Prop("max", "1"), maxV);
                        MutableState(hit).value = minV + t * (maxV - minV);
                    }
                }
            }
            else
            {
                // 命中非交互 UI（Panel/Text）仍可选择消费——S1：仅交互控件消费，
                // 但半透明 HUD 背景若需拦截，可给 Panel 设 properties.blockInput=true
                const UiNodeId any = [&]() -> UiNodeId {
                    for (auto it = layout.order.rbegin(); it != layout.order.rend(); ++it)
                    {
                        auto rectIt = layout.rects.find(*it);
                        if (rectIt != layout.rects.end() && rectIt->second.Contains(ev.pos))
                            return *it;
                    }
                    return {};
                }();
                if (!any.empty())
                {
                    const UiNode* n = nullptr;
                    ForEachNode(doc.root, [&](const UiNode& node) {
                        if (!n && node.id == any) n = &node;
                    });
                    bool block = false;
                    if (n) ParseUiBool(n->Prop("blockInput", "false"), block);
                    if (block) result.consumed = true;
                }
            }
        }
        else if (ev.phase == UiPointerPhase::Up && ev.button == 0)
        {
            if (!pressed_id_.empty())
            {
                MutableState(pressed_id_).pressed = false;
                if (pressed_id_ == hit)
                {
                    result.clickedId = pressed_id_;
                    result.consumed = true;
                }
                else
                {
                    // 移出后松开：仍消费 Up，避免穿透
                    result.consumed = true;
                }
                pressed_id_.clear();
            }
        }
        else if (ev.phase == UiPointerPhase::Move)
        {
            if (!pressed_id_.empty())
            {
                result.consumed = true;
                // 拖动 Slider
                const UiNode* node = nullptr;
                ForEachNode(doc.root, [&](const UiNode& n) {
                    if (!node && n.id == pressed_id_) node = &n;
                });
                if (node && node->type == UiNodeType::Slider)
                {
                    auto rectIt = layout.rects.find(pressed_id_);
                    if (rectIt != layout.rects.end() && rectIt->second.w > 0.f)
                    {
                        float t = (ev.pos.x - rectIt->second.x) / rectIt->second.w;
                        if (t < 0.f) t = 0.f;
                        if (t > 1.f) t = 1.f;
                        float minV = 0.f, maxV = 1.f;
                        ParseUiFloat(node->Prop("min", "0"), minV);
                        ParseUiFloat(node->Prop("max", "1"), maxV);
                        MutableState(pressed_id_).value = minV + t * (maxV - minV);
                    }
                }
            }
            else if (!hit.empty())
                result.consumed = true;
        }

        return result;
    }
}
