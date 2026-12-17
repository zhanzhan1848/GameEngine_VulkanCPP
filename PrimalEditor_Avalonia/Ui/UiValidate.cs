using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;

namespace PrimalEditor_Avalonia.Ui;

/// <summary>runtime-ui S3/T3.3：排版与绑定诊断（供 ui.validate 与单测）。</summary>
public static class UiValidate
{
    public sealed record Issue(
        string Code,
        string NodeId,
        string Message,
        float[]? Rect = null,
        string? OtherNodeId = null);

    public sealed class Options
    {
        public int WidthPx { get; init; } = 1280;
        public int HeightPx { get; init; } = 720;
        public float SafeLeft { get; init; }
        public float SafeTop { get; init; }
        public float SafeRight { get; init; }
        public float SafeBottom { get; init; }
        /// <summary>可选：节点布局矩形（物理像素）。null 则跳过几何检查。</summary>
        public Func<string, (float X, float Y, float W, float H)?>? GetRect { get; init; }
        /// <summary>绑定求值上下文；null 表示无数据源（全部绑定视为可诊断）。</summary>
        public object? BindingContext { get; init; }
        /// <summary>截断启发式：平均字宽（物理像素）。</summary>
        public float ApproxCharWidthPx { get; init; } = 8f;
    }

    public static List<Issue> Run(UiDocument doc, Options? options = null)
    {
        options ??= new Options();
        var issues = new List<Issue>();

        foreach (var err in doc.Validate())
        {
            var id = TryExtractId(err) ?? "";
            issues.Add(new Issue("structure", id, err));
        }

        var resolved = UiEvaluator.Evaluate(doc, options.BindingContext);
        CollectMissingBindings(resolved, issues);

        if (options.GetRect != null)
        {
            var rects = new Dictionary<string, (float X, float Y, float W, float H)>(StringComparer.Ordinal);
            CollectIds(doc.Root, id =>
            {
                var r = options.GetRect(id);
                if (r.HasValue) rects[id] = r.Value;
            });

            var viewL = options.SafeLeft;
            var viewT = options.SafeTop;
            var viewR = options.WidthPx - options.SafeRight;
            var viewB = options.HeightPx - options.SafeBottom;

            foreach (var (id, r) in rects)
            {
                if (r.W <= 0 || r.H <= 0) continue;
                if (r.X < viewL || r.Y < viewT || r.X + r.W > viewR || r.Y + r.H > viewB)
                {
                    var code = (options.SafeLeft > 0 || options.SafeTop > 0 || options.SafeRight > 0 || options.SafeBottom > 0)
                        ? "safe_area"
                        : "out_of_bounds";
                    issues.Add(new Issue(code, id,
                        $"节点 '{id}' 矩形越出安全区/视口 [{viewL},{viewT}]-[{viewR},{viewB}]",
                        new[] { r.X, r.Y, r.W, r.H }));
                }
            }

            var ids = rects.Keys.OrderBy(k => k, StringComparer.Ordinal).ToList();
            for (var i = 0; i < ids.Count; i++)
            {
                for (var j = i + 1; j < ids.Count; j++)
                {
                    var a = rects[ids[i]];
                    var b = rects[ids[j]];
                    if (!Intersects(a, b)) continue;
                    issues.Add(new Issue("overlap", ids[i],
                        $"节点 '{ids[i]}' 与 '{ids[j]}' 矩形重叠",
                        new[] { a.X, a.Y, a.W, a.H },
                        ids[j]));
                }
            }

            CollectTruncateHeuristics(doc.Root, rects, options.ApproxCharWidthPx, issues);
        }

        return issues;
    }

    private static void CollectMissingBindings(ResolvedUiNode node, List<Issue> issues)
    {
        foreach (var (path, status) in node.BindingStatus)
        {
            if (!string.Equals(status, "missing", StringComparison.Ordinal)) continue;
            issues.Add(new Issue("missing_binding", node.Id,
                $"节点 '{node.Id}' 绑定路径缺失: {path}"));
        }
        foreach (var c in node.Children)
            CollectMissingBindings(c, issues);
    }

    private static void CollectTruncateHeuristics(
        UiNode node,
        Dictionary<string, (float X, float Y, float W, float H)> rects,
        float charW,
        List<Issue> issues)
    {
        if ((node.Type is "Text" or "Button" or "StatusBadge" or "TextInput")
            && node.Properties.TryGetValue("text", out var text)
            && !string.IsNullOrEmpty(text)
            && rects.TryGetValue(node.Id, out var r)
            && r.W > 0)
        {
            var est = text.Length * charW;
            if (est > r.W + 0.5f)
            {
                issues.Add(new Issue("truncate", node.Id,
                    $"节点 '{node.Id}' 文本估测宽度 {est:0.#}px > 矩形宽 {r.W:0.#}px（heuristic）",
                    new[] { r.X, r.Y, r.W, r.H }));
            }
        }
        foreach (var c in node.Children)
            CollectTruncateHeuristics(c, rects, charW, issues);
    }

    private static bool Intersects((float X, float Y, float W, float H) a, (float X, float Y, float W, float H) b)
    {
        if (a.W <= 0 || a.H <= 0 || b.W <= 0 || b.H <= 0) return false;
        return a.X < b.X + b.W && a.X + a.W > b.X && a.Y < b.Y + b.H && a.Y + a.H > b.Y;
    }

    private static void CollectIds(UiNode node, Action<string> visit)
    {
        if (!string.IsNullOrEmpty(node.Id)) visit(node.Id);
        foreach (var c in node.Children) CollectIds(c, visit);
    }

    private static string? TryExtractId(string err)
    {
        // "重复节点 Id: foo" / "未知控件类型 'X'（节点 foo）"
        const string dup = "重复节点 Id: ";
        if (err.StartsWith(dup, StringComparison.Ordinal))
            return err[dup.Length..].Trim();
        var open = err.LastIndexOf('（');
        var close = err.LastIndexOf('）');
        if (open >= 0 && close > open)
        {
            var inner = err[(open + 1)..close];
            if (inner.StartsWith("节点 ", StringComparison.Ordinal))
                return inner["节点 ".Length..].Trim();
        }
        return null;
    }

    public static float ParseFloat(string? s, float fallback = 0f)
    {
        if (string.IsNullOrWhiteSpace(s)) return fallback;
        return float.TryParse(s, NumberStyles.Float, CultureInfo.InvariantCulture, out var v) ? v : fallback;
    }
}
