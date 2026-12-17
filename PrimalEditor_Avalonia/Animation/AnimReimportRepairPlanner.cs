using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json.Nodes;

namespace PrimalEditor_Avalonia.Animation;

/// <summary>
/// character-animation S4-B4.4：重导入失配的修复请求（纯逻辑，无原生依赖）。
/// 修复 = 把 <c>missingJoints</c>（骨架有、文件无）中的骨骼映射到 <c>extraNodes</c>（文件有、骨架无）中的节点，
/// 结果写入 .panim.json 的 <c>jointRenames</c>。图层遮罩保持不变。
/// </summary>
public static class AnimReimportRepairPlanner
{
    /// <summary>
    /// 校验修复请求是否可由当前对账报告支持。返回首个错误信息；null 表示请求合法。
    /// </summary>
    /// <param name="report">anim.reimport.check 的原生报告（含 missingJoints / extraNodes）。</param>
    /// <param name="renames">骨骼名 → glTF 节点名。</param>
    /// <param name="existing">分层文件已有的 jointRenames（写盘前检查节点冲突，避免先写后被引擎拒绝）。</param>
    public static string? ValidateRequest(JsonNode? report, IReadOnlyDictionary<string, string> renames,
        IReadOnlyDictionary<string, string>? existing = null)
    {
        var missing = ToSet(report?["missingJoints"]);
        var extra = ToSet(report?["extraNodes"]);
        var claimedNodes = new HashSet<string>(StringComparer.Ordinal);
        var existingOwner = new Dictionary<string, string>(StringComparer.Ordinal);
        if (existing != null)
        {
            foreach (var (joint, node) in existing) existingOwner[node] = joint;
        }
        foreach (var (joint, node) in renames)
        {
            if (!missing.Contains(joint))
                return $"骨骼 '{joint}' 不在 missingJoints 中（只能修复重导入失配的骨骼）";
            if (!extra.Contains(node))
                return $"节点 '{node}' 不在 extraNodes 中（映射目标必须是文件中存在且未被匹配的节点）";
            if (!claimedNodes.Add(node))
                return $"节点 '{node}' 被多个骨骼同时映射";
            if (existingOwner.TryGetValue(node, out var owner) && owner != joint)
                return $"节点 '{node}' 已被骨骼 '{owner}' 占用（jointRenames 中一个节点只能对应一个骨骼）";
        }
        return null;
    }

    /// <summary>把已通过校验的映射写入文档的 jointRenames（同名骨骼覆盖；其余映射保留）。</summary>
    public static void Apply(AnimLayerDocument doc, IReadOnlyDictionary<string, string> renames)
    {
        doc.JointRenames ??= new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var (joint, node) in renames)
        {
            doc.JointRenames[joint] = node;
        }
    }

    private static HashSet<string> ToSet(JsonNode? node)
    {
        var set = new HashSet<string>(StringComparer.Ordinal);
        if (node is JsonArray arr)
        {
            foreach (var item in arr)
            {
                var text = item?.GetValue<string>();
                if (!string.IsNullOrEmpty(text)) set.Add(text);
            }
        }
        return set;
    }
}
