#include "UiRuntime.h"

#include <algorithm>

namespace primal::ui
{
    bool UiRuntime::LoadDocumentJson(std::string_view json, std::string& error)
    {
        UiDocument parsed;
        if (!ParseUiDocument(json, parsed, error))
            return false;
        return LoadDocument(std::move(parsed), error);
    }

    bool UiRuntime::LoadDocument(UiDocument doc, std::string& error)
    {
        std::vector<std::string> errs;
        if (!ValidateUiDocument(doc, errs))
        {
            error = errs.empty() ? "validate failed" : errs.front();
            return false;
        }
        doc_ = std::move(doc);
        input_.Reset();
        diags_.clear();
        pending_click_.clear();
        return true;
    }

    void UiRuntime::BuildDrawForNode(const UiNode& node)
    {
        if (!node.layout.visible) return;
        auto it = layout_.rects.find(node.id);
        if (it == layout_.rects.end()) return;
        const Rect& r = it->second;

        ColorRGBA bg{ 0, 0, 0, 0 };
        if (node.HasProp("background"))
            ParseUiColor(node.Prop("background", ""), bg);

        const UiWidgetState* st = input_.State(node.id);
        const bool hovered = st && st->hovered;
        const bool pressed = st && st->pressed;
        const bool disabled = st && st->disabled;

        if (node.type == UiNodeType::Button)
        {
            ColorRGBA c = bg.a > 0.f ? bg : ColorRGBA{ 0.2f, 0.45f, 0.85f, 1.f };
            if (disabled) c = { 0.35f, 0.35f, 0.35f, 1.f };
            else if (pressed) { c.r *= 0.7f; c.g *= 0.7f; c.b *= 0.7f; }
            else if (hovered) { c.r = std::min(1.f, c.r * 1.15f); c.g = std::min(1.f, c.g * 1.15f); c.b = std::min(1.f, c.b * 1.15f); }
            draw_.AddRect(r, c, 4.f, node.id);
        }
        else if (node.type == UiNodeType::Panel || node.type == UiNodeType::Flex)
        {
            if (bg.a > 0.f)
                draw_.AddRect(r, bg, 0.f, node.id);
        }
        else if (node.type == UiNodeType::ProgressBar || node.type == UiNodeType::Slider)
        {
            ColorRGBA track = bg.a > 0.f ? bg : ColorRGBA{ 0.15f, 0.15f, 0.15f, 1.f };
            draw_.AddRect(r, track, 2.f, node.id);
            float minV = 0.f, maxV = 1.f, value = 0.f;
            ParseUiFloat(node.Prop("min", "0"), minV);
            ParseUiFloat(node.Prop("max", "1"), maxV);
            ParseUiFloat(node.Prop("value", "0"), value);
            if (st && (st->pressed || st->value != 0.f))
                value = st->value;
            float t = (maxV > minV) ? (value - minV) / (maxV - minV) : 0.f;
            if (t < 0.f) t = 0.f;
            if (t > 1.f) t = 1.f;
            Rect fill = r;
            fill.w = r.w * t;
            ColorRGBA fillC{ 0.2f, 0.8f, 0.35f, 1.f };
            if (node.HasProp("fill")) ParseUiColor(node.Prop("fill", ""), fillC);
            draw_.AddRect(fill, fillC, 2.f, node.id);
        }
        else if (node.type == UiNodeType::Image)
        {
            const std::string& path = node.Prop("image", "");
            if (path.empty())
            {
                draw_.AddRect(r, ColorRGBA{ 1.f, 0.f, 1.f, 0.35f }, 0.f, node.id); // 缺图占位洋红
                UiDiagnostic d;
                d.severity = UiDiagnostic::Severity::Warning;
                d.code = "image.missing";
                d.nodeId = node.id;
                d.message = "image path empty or missing";
                diags_.push_back(d);
            }
            else
            {
                // S1：无纹理加载器时仍画占位并诊断（路径非空但资源未接）
                draw_.AddRect(r, ColorRGBA{ 0.4f, 0.4f, 0.45f, 1.f }, 0.f, node.id);
                UiDiagnostic d;
                d.severity = UiDiagnostic::Severity::Info;
                d.code = "image.unresolved";
                d.nodeId = node.id;
                d.message = "image '" + path + "' pending texture upload";
                diags_.push_back(d);
            }
        }

        if (node.type == UiNodeType::Text || node.type == UiNodeType::Button)
        {
            const std::string& text = node.Prop("text", "");
            float fs = 16.f;
            ParseUiFloat(node.Prop("fontSize", "16"), fs);
            fs *= last_vp_.contentScale;
            ColorRGBA tc{ 1, 1, 1, 1 };
            if (node.HasProp("color")) ParseUiColor(node.Prop("color", ""), tc);
            float penX = r.x + 4.f * last_vp_.contentScale;
            float penY = r.y + fs; // baseline 近似
            size_t i = 0;
            while (i < text.size())
            {
                char32_t cp = 0;
                if (!UiFontAtlas::DecodeUtf8(text, i, cp)) break;
                if (cp == U'\n')
                {
                    penX = r.x + 4.f * last_vp_.contentScale;
                    penY += fs * 1.2f;
                    continue;
                }
                UiGlyphQuad q;
                UiDiagnostic diag;
                fonts_.GetGlyphQuad(cp, fs, penX, penY, q, &diag);
                if (q.placeholder && !diag.code.empty())
                {
                    diag.nodeId = node.id;
                    diags_.push_back(diag);
                }
                draw_.AddGlyph(q, tc, node.id);
                penX += fonts_.Advance(cp, fs);
            }
        }

        for (const UiNode& c : node.children)
            BuildDrawForNode(c);
    }

    void UiRuntime::LayoutAndBuild(const UiLayoutViewport& vp)
    {
        last_vp_ = vp;
        diags_.clear();
        layout_ = LayoutUiDocument(doc_, vp);
        draw_.Clear();
        BuildDrawForNode(doc_.root);
    }

    bool UiRuntime::ProcessPointer(const UiPointerEvent& ev)
    {
        const UiInputResult r = input_.Process(doc_, layout_, ev);
        if (!r.clickedId.empty())
            pending_click_ = r.clickedId;
        for (const auto& d : r.diagnostics)
            diags_.push_back(d);
        return r.consumed;
    }

    UiNodeId UiRuntime::ConsumeClicked()
    {
        UiNodeId id = pending_click_;
        pending_click_.clear();
        return id;
    }
}
