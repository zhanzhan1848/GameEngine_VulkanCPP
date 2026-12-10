using System;
using System.Collections.ObjectModel;
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Text.Json.Nodes;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using PrimalEditor_Avalonia.Native;

namespace PrimalEditor_Avalonia.ViewModels;

/// <summary>
/// character-animation S4-B4.4/D3：只读重导入修复表 ViewModel。
/// 展示 anim.reimport.check 返回的 missingJoints / extraNodes / layerRepairs，不原地修改资产。
/// </summary>
public sealed partial class AnimReimportRepairViewModel : ViewModelBase
{
    public const string DefaultPreservationNotice =
        "只读修复表：重导入失配不会清零图层/遮罩/事件；请通过 CLI `anim.reimport.repair` 写入 jointRenames 后重新对账。";

    [ObservableProperty] private string _skeletonPath = string.Empty;
    [ObservableProperty] private string _gltfPath = string.Empty;
    [ObservableProperty] private string _layersPath = string.Empty;
    [ObservableProperty] private bool _ok;
    [ObservableProperty] private int _nodeCount;
    [ObservableProperty] private int _eventCount;
    [ObservableProperty] private double _maxError;
    [ObservableProperty] private string _statusSummary = "尚未加载对账报告。";
    [ObservableProperty] private string _errorMessage = string.Empty;

    public string PreservationNotice => DefaultPreservationNotice;

    public ObservableCollection<string> MissingJoints { get; } = new();
    public ObservableCollection<string> ExtraNodes { get; } = new();
    public ObservableCollection<string> LayerRepairs { get; } = new();

    /// <summary>从 anim.reimport.check 的 JSON 报告填充只读列表（纯逻辑，无原生依赖）。</summary>
    public bool LoadReportJson(string? reportJson)
    {
        MissingJoints.Clear();
        ExtraNodes.Clear();
        LayerRepairs.Clear();
        Ok = false;
        NodeCount = 0;
        EventCount = 0;
        MaxError = 0;
        ErrorMessage = string.Empty;

        if (string.IsNullOrWhiteSpace(reportJson))
        {
            ErrorMessage = "对账报告为空。";
            StatusSummary = "加载失败";
            return false;
        }

        JsonNode? root;
        try
        {
            root = JsonNode.Parse(reportJson);
        }
        catch (JsonException ex)
        {
            ErrorMessage = $"JSON 解析失败：{ex.Message}";
            StatusSummary = "加载失败";
            return false;
        }

        if (root is not JsonObject obj)
        {
            ErrorMessage = "对账报告根节点不是 JSON 对象。";
            StatusSummary = "加载失败";
            return false;
        }

        Ok = obj["ok"]?.GetValue<bool>() ?? false;
        NodeCount = obj["nodeCount"]?.GetValue<int>() ?? 0;
        EventCount = obj["eventCount"]?.GetValue<int>() ?? 0;
        MaxError = obj["maxError"]?.GetValue<double>() ?? 0;

        FillStringList(obj["missingJoints"], MissingJoints);
        FillStringList(obj["extraNodes"], ExtraNodes);
        FillLayerRepairs(obj["layerRepairs"], LayerRepairs);

        StatusSummary = Ok
            ? $"通过 (nodes={NodeCount}, events={EventCount}, maxErr={MaxError.ToString("G4", CultureInfo.InvariantCulture)})"
            : $"存在失配 (missing={MissingJoints.Count}, extra={ExtraNodes.Count}, layerRepairs={LayerRepairs.Count})";
        return true;
    }

    [RelayCommand]
    private void RunCheck()
    {
        if (string.IsNullOrWhiteSpace(SkeletonPath) || string.IsNullOrWhiteSpace(GltfPath))
        {
            ErrorMessage = "请先填写 Skeleton (.skel) 与 glTF (.gltf) 路径。";
            StatusSummary = "参数不完整";
            return;
        }

        if (!File.Exists(SkeletonPath))
        {
            ErrorMessage = $"找不到骨架文件：{SkeletonPath}";
            StatusSummary = "文件不存在";
            return;
        }

        if (!File.Exists(GltfPath))
        {
            ErrorMessage = $"找不到 glTF 文件：{GltfPath}";
            StatusSummary = "文件不存在";
            return;
        }

        try
        {
            var layers = string.IsNullOrWhiteSpace(LayersPath) ? string.Empty : LayersPath;
            _ = AnimGltfNative.ReimportCheck(SkeletonPath, layers, GltfPath, out var reportJson);
            LoadReportJson(reportJson);
        }
        catch (Exception ex)
        {
            ErrorMessage = $"调用原生对账失败：{ex.Message}";
            StatusSummary = "调用失败";
        }
    }

    private static void FillStringList(JsonNode? node, ObservableCollection<string> target)
    {
        if (node is not JsonArray arr) return;
        foreach (var item in arr)
        {
            var text = item?.GetValue<string>();
            if (!string.IsNullOrWhiteSpace(text))
                target.Add(text);
        }
    }

    private static void FillLayerRepairs(JsonNode? node, ObservableCollection<string> target)
    {
        if (node is not JsonArray arr) return;
        foreach (var item in arr)
        {
            if (item is null) continue;
            if (item is JsonValue v && v.TryGetValue<string>(out var s))
            {
                if (!string.IsNullOrWhiteSpace(s)) target.Add(s);
                continue;
            }
            if (item is JsonObject obj)
            {
                var layer = obj["layer"]?.ToString() ?? "?";
                var joint = obj["joint"]?.ToString() ?? obj["missingJoint"]?.ToString() ?? "?";
                var action = obj["action"]?.ToString() ?? obj["reason"]?.ToString() ?? "preserved";
                target.Add($"[{layer}] {joint} -> {action}");
                continue;
            }
            target.Add(item.ToJsonString());
        }
    }
}
