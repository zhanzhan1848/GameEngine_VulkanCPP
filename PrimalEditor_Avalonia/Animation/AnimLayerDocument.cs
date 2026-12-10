using System;
using System.Collections.Generic;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace PrimalEditor_Avalonia.Animation;

/// <summary>
/// character-animation S3：.panim.json（schemaVersion=1）C# 文档模型，
/// 与 Engine/Animation/AnimLayer.h 保持字段与语义一致。
/// </summary>
public sealed class AnimLayerDocument
{
    public const int CurrentSchemaVersion = 1;

    [JsonPropertyName("schemaVersion")]
    public int SchemaVersion { get; set; } = CurrentSchemaVersion;

    [JsonPropertyName("baseClipIndex")]
    public int BaseClipIndex { get; set; }

    [JsonPropertyName("layers")]
    public List<AnimLayerEntry> Layers { get; set; } = new();

    [JsonPropertyName("events")]
    public List<AnimEventEntry> Events { get; set; } = new();

    private static readonly JsonSerializerOptions s_jsonOptions = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
    };

    public string Serialize() => JsonSerializer.Serialize(this, s_jsonOptions);

    public static (AnimLayerDocument? Doc, string? Error) Load(string json)
    {
        if (string.IsNullOrWhiteSpace(json))
            return (null, "empty .panim.json");
        try
        {
            var doc = JsonSerializer.Deserialize<AnimLayerDocument>(json, s_jsonOptions);
            if (doc == null) return (null, "null .panim.json root");
            if (doc.SchemaVersion != CurrentSchemaVersion)
                return (null, $"unsupported schemaVersion {doc.SchemaVersion} (expected {CurrentSchemaVersion})");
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

public sealed class AnimLayerEntry
{
    [JsonPropertyName("name")]
    public string Name { get; set; } = "";

    [JsonPropertyName("clipIndex")]
    public int ClipIndex { get; set; }

    [JsonPropertyName("mode")]
    public string Mode { get; set; } = "override";

    [JsonPropertyName("weight")]
    public float Weight { get; set; } = 1f;

    [JsonPropertyName("mask")]
    public List<string> Mask { get; set; } = new();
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
    public static List<AnimValidationIssue> Validate(AnimLayerDocument doc, IReadOnlySet<string>? knownJoints = null)
    {
        var issues = new List<AnimValidationIssue>();
        if (doc.SchemaVersion != AnimLayerDocument.CurrentSchemaVersion)
        {
            issues.Add(new AnimValidationIssue("anim.schema", "error", "schemaVersion",
                $"unsupported schemaVersion {doc.SchemaVersion}"));
        }
        if (doc.BaseClipIndex < 0)
        {
            issues.Add(new AnimValidationIssue("anim.base_clip", "error", "baseClipIndex",
                $"baseClipIndex must be >= 0 (got {doc.BaseClipIndex})"));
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

        return issues;
    }
}
