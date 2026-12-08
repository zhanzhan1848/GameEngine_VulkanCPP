using System;
using System.Collections.Generic;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace PrimalEditor_Avalonia.Ui;

/// <summary>runtime-ui S3：.ptheme.json 主题（token + role 默认）。</summary>
public sealed class UiTheme
{
    public const int CurrentSchemaVersion = 1;

    public int SchemaVersion { get; set; } = CurrentSchemaVersion;
    public string Name { get; set; } = "";
    public Dictionary<string, string> Tokens { get; set; } = new(StringComparer.Ordinal);
    /// <summary>控件类型 → 属性默认（值可为 $token）。</summary>
    public Dictionary<string, Dictionary<string, string>> Roles { get; set; } = new(StringComparer.Ordinal);

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    public static (UiTheme? theme, string? error) Load(string json)
    {
        try
        {
            var t = JsonSerializer.Deserialize<UiTheme>(json, JsonOptions);
            if (t == null) return (null, "theme deserialize null");
            if (t.SchemaVersion > CurrentSchemaVersion)
                return (null, $"theme schemaVersion {t.SchemaVersion} exceeds {CurrentSchemaVersion}");
            return (t, null);
        }
        catch (JsonException ex)
        {
            return (null, $"theme JSON 非法: {ex.Message}");
        }
    }

    /// <summary>展开 $token；缺 token 写入 missing 列表（不静默填色）。</summary>
    public Dictionary<string, Dictionary<string, string>> Resolve(out List<string> missingTokens)
    {
        missingTokens = new List<string>();
        var resolved = new Dictionary<string, Dictionary<string, string>>(StringComparer.Ordinal);
        foreach (var (role, props) in Roles)
        {
            var dst = new Dictionary<string, string>(StringComparer.Ordinal);
            foreach (var (key, raw) in props)
            {
                if (!string.IsNullOrEmpty(raw) && raw[0] == '$')
                {
                    var tok = raw.Substring(1);
                    if (Tokens.TryGetValue(tok, out var val))
                        dst[key] = val;
                    else
                    {
                        missingTokens.Add($"{role}.{key}:${tok}");
                        dst[key] = raw;
                    }
                }
                else
                    dst[key] = raw;
            }
            resolved[role] = dst;
        }
        return resolved;
    }

    /// <summary>
    /// 有效属性：绑定覆盖 → 节点自身 → 主题 role → 静态默认。
    /// </summary>
    public static string EffectiveProp(
        Dictionary<string, string>? bindingOverrides,
        Dictionary<string, string> nodeProps,
        Dictionary<string, Dictionary<string, string>>? resolvedRoles,
        string type,
        string key,
        string fallback)
    {
        if (bindingOverrides != null && bindingOverrides.TryGetValue(key, out var b))
            return b;
        if (nodeProps.TryGetValue(key, out var n))
            return n;
        if (resolvedRoles != null
            && resolvedRoles.TryGetValue(type, out var role)
            && role.TryGetValue(key, out var t))
            return t;
        return fallback;
    }
}

/// <summary>可复用组件库（.pui.comp.json）。</summary>
public sealed class UiComponentLibrary
{
    public const int CurrentSchemaVersion = 1;

    public int SchemaVersion { get; set; } = CurrentSchemaVersion;
    public Dictionary<string, UiNode> Components { get; set; } = new(StringComparer.Ordinal);

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = true,
    };

    public static (UiComponentLibrary? lib, string? error) Load(string json)
    {
        try
        {
            var lib = JsonSerializer.Deserialize<UiComponentLibrary>(json, JsonOptions);
            if (lib == null) return (null, "component library deserialize null");
            if (lib.SchemaVersion > CurrentSchemaVersion)
                return (null, $"component schemaVersion {lib.SchemaVersion} exceeds {CurrentSchemaVersion}");
            return (lib, null);
        }
        catch (JsonException ex)
        {
            return (null, $"component library JSON 非法: {ex.Message}");
        }
    }
}
