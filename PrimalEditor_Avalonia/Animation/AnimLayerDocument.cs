using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace PrimalEditor_Avalonia.Animation;

/// <summary>
/// character-animation S3/S4：.panim.json C# 文档模型，与 Engine/Animation/AnimLayer.h 保持字段与语义一致。
/// schemaVersion=1：fk 层 + 事件（S3）。schemaVersion=2（S4-B4.1）：新增 kind=ik 层（chain/pole/space/target）与顶层 crossfade。
/// v2 字段仅在 schemaVersion=2 文档中合法；null 字段不写出，保证 v1 文件保存后字节级不变。
/// </summary>
public sealed class AnimLayerDocument
{
    public const int CurrentSchemaVersion = 1;
    public const int IkSchemaVersion = 2;

    [JsonPropertyName("schemaVersion")]
    public int SchemaVersion { get; set; } = CurrentSchemaVersion;

    [JsonPropertyName("baseClipIndex")]
    public int BaseClipIndex { get; set; }

    [JsonPropertyName("crossfade")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public AnimCrossfadeEntry? Crossfade { get; set; }

    [JsonPropertyName("layers")]
    public List<AnimLayerEntry> Layers { get; set; } = new();

    [JsonPropertyName("events")]
    public List<AnimEventEntry> Events { get; set; } = new();

    /// <summary>
    /// 重导入改名映射（骨架关节名 → glTF 节点名，S4-B4.4）。仅影响重导入时的节点匹配；
    /// 图层遮罩仍按骨架关节名保存。为 null 时不写出字段，保证无映射文件字节级不变。
    /// </summary>
    [JsonPropertyName("jointRenames")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public Dictionary<string, string>? JointRenames { get; set; }

    private static readonly JsonSerializerOptions s_jsonOptions = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
    };

    public static bool IsSupportedSchemaVersion(int version) => version == CurrentSchemaVersion || version == IkSchemaVersion;

    public string Serialize() => JsonSerializer.Serialize(this, s_jsonOptions);

    public static (AnimLayerDocument? Doc, string? Error) Load(string json)
    {
        if (string.IsNullOrWhiteSpace(json))
            return (null, "empty .panim.json");
        try
        {
            var doc = JsonSerializer.Deserialize<AnimLayerDocument>(json, s_jsonOptions);
            if (doc == null) return (null, "null .panim.json root");
            if (!IsSupportedSchemaVersion(doc.SchemaVersion))
                return (null, $"unsupported schemaVersion {doc.SchemaVersion} (expected {CurrentSchemaVersion} or {IkSchemaVersion})");
            doc.Layers ??= new List<AnimLayerEntry>();
            doc.Events ??= new List<AnimEventEntry>();
            return (doc, null);
        }
        catch (Exception ex)
        {
            return (null, ex.Message);
        }
    }
}

public sealed class AnimCrossfadeEntry
{
    /// <summary>目标 clip 序号（≥0）。</summary>
    [JsonPropertyName("to")]
    public int To { get; set; }

    /// <summary>目标 clip 采样起点（秒，≥0）。</summary>
    [JsonPropertyName("toTime")]
    public float ToTime { get; set; }

    /// <summary>常量混合系数 ∈ [0,1]：0 = 全 base，1 = 全 to。</summary>
    [JsonPropertyName("alpha")]
    public float Alpha { get; set; }
}

public sealed class AnimLayerEntry
{
    [JsonPropertyName("name")]
    public string Name { get; set; } = "";

    /// <summary>仅 kind=fk 使用；kind=ik 时被忽略。</summary>
    [JsonPropertyName("clipIndex")]
    public int ClipIndex { get; set; }

    [JsonPropertyName("mode")]
    public string Mode { get; set; } = "override";

    [JsonPropertyName("weight")]
    public float Weight { get; set; } = 1f;

    [JsonPropertyName("mask")]
    public List<string> Mask { get; set; } = new();

    /// <summary>schemaVersion=2：层类型 fk|ik；null 视为 fk（不写出，保持 v1 形态）。</summary>
    [JsonPropertyName("kind")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Kind { get; set; }

    /// <summary>schemaVersion=2 ik 层：RigProfile ikChains 名。</summary>
    [JsonPropertyName("chain")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Chain { get; set; }

    /// <summary>schemaVersion=2 ik 层：空间；离线烘焙仅支持 "root"。</summary>
    [JsonPropertyName("space")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public string? Space { get; set; }

    /// <summary>schemaVersion=2 ik 层：极向量 [x,y,z]；缺省 [0,1,0]。</summary>
    [JsonPropertyName("pole")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public float[]? Pole { get; set; }

    /// <summary>schemaVersion=2 ik 层：目标关键帧（时间严格递增）。</summary>
    [JsonPropertyName("target")]
    [JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)]
    public List<AnimIkTargetKeyEntry>? Target { get; set; }

    [JsonIgnore]
    public bool IsIk => string.Equals(Kind, "ik", StringComparison.Ordinal);
}

public sealed class AnimIkTargetKeyEntry
{
    [JsonPropertyName("time")]
    public float Time { get; set; }

    /// <summary>骨架根空间，米。</summary>
    [JsonPropertyName("x")]
    public float X { get; set; }

    [JsonPropertyName("y")]
    public float Y { get; set; }

    [JsonPropertyName("z")]
    public float Z { get; set; }

    /// <summary>关键帧权重 ∈ [0,1]，与层权重相乘。</summary>
    [JsonPropertyName("weight")]
    public float Weight { get; set; } = 1f;
}

public sealed class AnimEventEntry
{
    [JsonPropertyName("time")]
    public float Time { get; set; }

    [JsonPropertyName("name")]
    public string Name { get; set; } = "";
}

public sealed record AnimValidationIssue(string Code, string Severity, string Target, string Message);

public static class AnimValidator
{
    /// <param name="doc">待校验文档。</param>
    /// <param name="knownJoints">可选：rig 已知关节名 / 别名集；非 null 时校验 fk 层 mask。</param>
    /// <param name="knownChains">可选：rig ikChains 名集；非 null 时校验 ik 层 chain 引用。</param>
    public static List<AnimValidationIssue> Validate(AnimLayerDocument doc,
        IReadOnlySet<string>? knownJoints = null, IReadOnlySet<string>? knownChains = null)
    {
        var issues = new List<AnimValidationIssue>();
        if (!AnimLayerDocument.IsSupportedSchemaVersion(doc.SchemaVersion))
        {
            issues.Add(new AnimValidationIssue("anim.schema", "error", "schemaVersion",
                $"unsupported schemaVersion {doc.SchemaVersion} (expected 1 or 2)"));
        }
        bool v2 = doc.SchemaVersion == AnimLayerDocument.IkSchemaVersion;

        if (doc.BaseClipIndex < 0)
        {
            issues.Add(new AnimValidationIssue("anim.base_clip", "error", "baseClipIndex",
                $"baseClipIndex must be >= 0 (got {doc.BaseClipIndex})"));
        }

        if (doc.Crossfade != null)
        {
            const string target = "crossfade";
            if (!v2)
            {
                issues.Add(new AnimValidationIssue("anim.crossfade_version", "error", target,
                    "crossfade requires schemaVersion 2"));
            }
            if (doc.Crossfade.To < 0)
            {
                issues.Add(new AnimValidationIssue("anim.crossfade_clip", "error", target,
                    $"crossfade.to {doc.Crossfade.To} must be >= 0"));
            }
            if (!float.IsFinite(doc.Crossfade.ToTime) || doc.Crossfade.ToTime < 0f)
            {
                issues.Add(new AnimValidationIssue("anim.crossfade_time", "error", target,
                    $"crossfade.toTime {doc.Crossfade.ToTime} must be finite and >= 0"));
            }
            if (!float.IsFinite(doc.Crossfade.Alpha) || doc.Crossfade.Alpha < 0f || doc.Crossfade.Alpha > 1f)
            {
                issues.Add(new AnimValidationIssue("anim.crossfade_alpha", "error", target,
                    $"crossfade.alpha {doc.Crossfade.Alpha} out of [0, 1]"));
            }
        }

        var seenLayers = new HashSet<string>(StringComparer.Ordinal);
        for (int i = 0; i < doc.Layers.Count; ++i)
        {
            var l = doc.Layers[i];
            var target = string.IsNullOrWhiteSpace(l.Name) ? $"layers[{i}]" : l.Name;
            if (string.IsNullOrWhiteSpace(l.Name))
            {
                issues.Add(new AnimValidationIssue("anim.layer_name", "error", target, "layer name is empty"));
            }
            else if (!seenLayers.Add(l.Name))
            {
                issues.Add(new AnimValidationIssue("anim.layer_duplicate", "error", target,
                    $"duplicate layer name '{l.Name}'"));
            }

            if (l.Mode != "override" && l.Mode != "additive")
            {
                issues.Add(new AnimValidationIssue("anim.layer_mode", "error", target,
                    $"invalid mode '{l.Mode}' (expected override|additive)"));
            }

            if (float.IsNaN(l.Weight) || float.IsInfinity(l.Weight) || l.Weight < 0f || l.Weight > 1f)
            {
                issues.Add(new AnimValidationIssue("anim.layer_weight", "error", target,
                    $"weight {l.Weight} out of [0, 1]"));
            }

            if (l.Kind != null && l.Kind != "fk" && l.Kind != "ik")
            {
                issues.Add(new AnimValidationIssue("anim.layer_kind", "error", target,
                    $"unknown layer kind '{l.Kind}' (expected fk|ik)"));
            }

            if (l.IsIk)
            {
                if (!v2)
                {
                    issues.Add(new AnimValidationIssue("anim.layer_kind_version", "error", target,
                        "kind=ik requires schemaVersion 2"));
                }
                ValidateIkLayer(l, target, knownChains, issues);
                continue;
            }

            if (l.Chain != null || l.Space != null || l.Pole != null || l.Target != null)
            {
                issues.Add(new AnimValidationIssue("anim.fk_ik_fields", "error", target,
                    "chain/space/pole/target apply only to kind=ik"));
            }

            if (l.ClipIndex < 0)
            {
                issues.Add(new AnimValidationIssue("anim.layer_clip", "error", target,
                    $"clipIndex {l.ClipIndex} must be >= 0"));
            }

            if (knownJoints != null && l.Mask != null)
            {
                foreach (var j in l.Mask)
                {
                    if (!knownJoints.Contains(j))
                    {
                        issues.Add(new AnimValidationIssue("anim.mask_joint_unknown", "error", target,
                            $"mask joint '{j}' not found in rig/skeleton"));
                    }
                }
            }
        }

        for (int i = 0; i < doc.Events.Count; ++i)
        {
            var ev = doc.Events[i];
            var target = string.IsNullOrWhiteSpace(ev.Name) ? $"events[{i}]" : ev.Name;
            if (string.IsNullOrWhiteSpace(ev.Name))
            {
                issues.Add(new AnimValidationIssue("anim.event_name", "error", target, "event name is empty"));
            }
            if (float.IsNaN(ev.Time) || float.IsInfinity(ev.Time) || ev.Time < 0f)
            {
                issues.Add(new AnimValidationIssue("anim.event_time", "error", target,
                    $"event time {ev.Time} must be finite and >= 0"));
            }
        }

        if (doc.JointRenames != null)
        {
            const string target = "jointRenames";
            var seenNodes = new HashSet<string>(StringComparer.Ordinal);
            foreach (var (joint, node) in doc.JointRenames)
            {
                if (string.IsNullOrWhiteSpace(joint))
                {
                    issues.Add(new AnimValidationIssue("anim.rename_key", "error", target,
                        "jointRenames key (skeleton joint name) is empty"));
                }
                if (string.IsNullOrWhiteSpace(node))
                {
                    issues.Add(new AnimValidationIssue("anim.rename_value", "error", target,
                        $"jointRenames['{joint}'] must name a glTF node (empty)"));
                }
                else if (!seenNodes.Add(node))
                {
                    issues.Add(new AnimValidationIssue("anim.rename_duplicate", "error", target,
                        $"glTF node '{node}' is mapped by more than one joint"));
                }
            }
        }

        return issues;
    }

    private static void ValidateIkLayer(AnimLayerEntry l, string target, IReadOnlySet<string>? knownChains,
        List<AnimValidationIssue> issues)
    {
        if (l.Mode != "override")
        {
            issues.Add(new AnimValidationIssue("anim.ik_mode", "error", target, "ik layer supports only mode=override"));
        }
        if (l.Mask is { Count: > 0 })
        {
            issues.Add(new AnimValidationIssue("anim.ik_mask", "error", target,
                "mask does not apply to ik layers (scope is the chain)"));
        }
        if (string.IsNullOrWhiteSpace(l.Chain))
        {
            issues.Add(new AnimValidationIssue("anim.ik_chain", "error", target,
                "ik layer requires chain (RigProfile ikChains name)"));
        }
        else if (knownChains != null && !knownChains.Contains(l.Chain))
        {
            issues.Add(new AnimValidationIssue("anim.ik_chain_unknown", "error", target,
                $"ik chain '{l.Chain}' not found in rig profile"));
        }
        if (l.Space != null && l.Space != "root")
        {
            issues.Add(new AnimValidationIssue("anim.ik_space", "error", target,
                $"space '{l.Space}' unsupported by offline bake (root only)"));
        }
        if (l.Pole != null && (l.Pole.Length != 3 || l.Pole.Any(v => !float.IsFinite(v))))
        {
            issues.Add(new AnimValidationIssue("anim.ik_pole", "error", target,
                "pole must be 3 finite components [x, y, z]"));
        }
        if (l.Target == null || l.Target.Count == 0)
        {
            issues.Add(new AnimValidationIssue("anim.ik_target", "error", target,
                "ik layer requires at least one target key"));
            return;
        }
        for (int k = 0; k < l.Target.Count; ++k)
        {
            var key = l.Target[k];
            if (!float.IsFinite(key.Time) || key.Time < 0f)
            {
                issues.Add(new AnimValidationIssue("anim.ik_target_time", "error", target,
                    $"target[{k}] time {key.Time} must be finite and >= 0"));
            }
            if (!float.IsFinite(key.X) || !float.IsFinite(key.Y) || !float.IsFinite(key.Z))
            {
                issues.Add(new AnimValidationIssue("anim.ik_target_value", "error", target,
                    $"target[{k}] x/y/z must be finite"));
            }
            if (!float.IsFinite(key.Weight) || key.Weight < 0f || key.Weight > 1f)
            {
                issues.Add(new AnimValidationIssue("anim.ik_target_weight", "error", target,
                    $"target[{k}] weight {key.Weight} out of [0, 1]"));
            }
            if (k > 0 && float.IsFinite(key.Time) && float.IsFinite(l.Target[k - 1].Time) &&
                !(key.Time > l.Target[k - 1].Time))
            {
                issues.Add(new AnimValidationIssue("anim.ik_target_order", "error", target,
                    $"target[{k}] time {key.Time} must be strictly greater than the previous key"));
            }
        }
    }
}
