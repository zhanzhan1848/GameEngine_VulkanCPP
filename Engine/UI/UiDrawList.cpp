#include "UiDrawList.h"
#include "UiFontAtlas.h"

namespace primal::ui
{
    void UiDrawList::Clear()
    {
        vtx_.clear();
        idx_.clear();
        cmds_.clear();
        clip_stack_.clear();
    }

    void UiDrawList::PushClipRect(Rect r) { clip_stack_.push_back(r); }
    void UiDrawList::PopClipRect()
    {
        if (!clip_stack_.empty()) clip_stack_.pop_back();
    }

    void UiDrawList::EmitQuad(float x0, float y0, float x1, float y1,
                              float u0, float v0, float u1, float v1,
                              std::uint32_t rgba, UiDrawCmdType type, int page,
                              float rounding, const UiNodeId& id)
    {
        if (x1 < x0 || y1 < y0) return;
        const std::uint32_t base = static_cast<std::uint32_t>(vtx_.size());
        if (base + 4 > 0xFFFFu) return; // 16-bit index 上限

        UIVertex v{};
        v.rgba = rgba;
        v.x = x0; v.y = y0; v.u = u0; v.v = v0; vtx_.push_back(v);
        v.x = x1; v.y = y0; v.u = u1; v.v = v0; vtx_.push_back(v);
        v.x = x1; v.y = y1; v.u = u1; v.v = v1; vtx_.push_back(v);
        v.x = x0; v.y = y1; v.u = u0; v.v = v1; vtx_.push_back(v);

        const std::uint32_t i0 = static_cast<std::uint32_t>(idx_.size());
        idx_.push_back(static_cast<std::uint16_t>(base + 0));
        idx_.push_back(static_cast<std::uint16_t>(base + 1));
        idx_.push_back(static_cast<std::uint16_t>(base + 2));
        idx_.push_back(static_cast<std::uint16_t>(base + 0));
        idx_.push_back(static_cast<std::uint16_t>(base + 2));
        idx_.push_back(static_cast<std::uint16_t>(base + 3));

        UiDrawCmd cmd{};
        cmd.type = type;
        cmd.vtxOffset = base;
        cmd.idxOffset = i0;
        cmd.idxCount = 6;
        cmd.texturePage = page;
        cmd.rgba = rgba;
        cmd.rounding = rounding;
        cmd.nodeId = id;
        if (!clip_stack_.empty()) cmd.clip = clip_stack_.back();
        cmds_.push_back(cmd);
    }

    void UiDrawList::AddRect(Rect r, ColorRGBA color, float rounding, const UiNodeId& id)
    {
        EmitQuad(r.x, r.y, r.Right(), r.Bottom(), 0.f, 0.f, 1.f, 1.f,
                 color.Pack(), UiDrawCmdType::Rect, -1, rounding, id);
    }

    void UiDrawList::AddLine(Vec2 a, Vec2 b, ColorRGBA color, float thickness, const UiNodeId& id)
    {
        // 轴对齐近似：扩展为细矩形
        float x0 = a.x < b.x ? a.x : b.x;
        float x1 = a.x < b.x ? b.x : a.x;
        float y0 = a.y < b.y ? a.y : b.y;
        float y1 = a.y < b.y ? b.y : a.y;
        if (x1 - x0 < thickness)
        {
            const float cx = (a.x + b.x) * 0.5f;
            x0 = cx - thickness * 0.5f;
            x1 = cx + thickness * 0.5f;
        }
        if (y1 - y0 < thickness)
        {
            const float cy = (a.y + b.y) * 0.5f;
            y0 = cy - thickness * 0.5f;
            y1 = cy + thickness * 0.5f;
        }
        EmitQuad(x0, y0, x1, y1, 0.f, 0.f, 1.f, 1.f,
                 color.Pack(), UiDrawCmdType::Line, -1, 0.f, id);
    }

    void UiDrawList::AddImage(Rect r, int texturePage, float u0, float v0, float u1, float v1,
                              ColorRGBA tint, const UiNodeId& id)
    {
        EmitQuad(r.x, r.y, r.Right(), r.Bottom(), u0, v0, u1, v1,
                 tint.Pack(), UiDrawCmdType::Image, texturePage, 0.f, id);
    }

    void UiDrawList::AddGlyph(const UiGlyphQuad& q, ColorRGBA color, const UiNodeId& id)
    {
        EmitQuad(q.x0, q.y0, q.x1, q.y1, q.u0, q.v0, q.u1, q.v1,
                 color.Pack(), UiDrawCmdType::TextGlyph, q.page, 0.f, id);
    }
}
