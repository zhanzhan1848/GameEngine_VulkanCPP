using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Ui;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>
/// runtime-ui S3/T3.4 Gate A：纯 CLI 生成游戏 HUD + 工业看板 → validate 自修 → save 往返。
/// 不依赖运行中编辑器窗口 / EngineDLL（几何项可跳过）。
/// </summary>
public sealed class UiT34AcceptanceTests : IDisposable
{
    private readonly string _root;
    private readonly Project _project;
    private readonly WorldEditorViewModel _worldEditor;

    public UiT34AcceptanceTests()
    {
        _root = Path.Combine(Path.GetTempPath(), "primal-ui-t34-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(_root);
        _project = Project.CreateNew("UiT34", _root);
        var scene = new Scene("Main");
        _project.Scenes.Add(scene);
        _worldEditor = new WorldEditorViewModel { Project = _project, ActiveScene = scene };
        EditorServices.WorldEditorOverride = _worldEditor;
        UiEditorState.Close();
    }

    public void Dispose()
    {
        UiEditorState.Close();
        EditorServices.WorldEditorOverride = null;
        try { Directory.Delete(_root, recursive: true); } catch { /* ignore */ }
    }

    private static CliResponse Invoke(string verb, object? params_ = null)
    {
        var registry = new CliCommandRegistry();
        registry.Register(new UiCommands());
        return registry.InvokeAsync(new CliRequest
        {
            Id = "t34",
            Verb = verb,
            Params = JsonSerializer.SerializeToElement(params_ ?? new { }),
        }).GetAwaiter().GetResult();
    }

    private static JsonElement Data(CliResponse response)
    {
        Assert.True(response.Ok, $"expected ok, got {response.Error?.Code}: {response.Error?.Message}");
        Assert.True(response.Data.HasValue);
        return response.Data!.Value;
    }

    [Fact]
    public void GameHud_CliGenerate_ValidateSelfHeal_SaveRoundTrip()
    {
        Data(Invoke("ui.doc.create", new { name = "hud_game_t34" }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "Text",
            id = "title",
            propertiesJson = "{\"text\":\"任务\",\"width\":\"40\",\"height\":\"24\"}",
        }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "ProgressBar",
            id = "hpBar",
            propertiesJson = "{\"value\":\"0.8\",\"width\":\"200\",\"height\":\"16\"}",
        }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "ComponentInstance",
            id = "card1",
            propertiesJson = "{\"component\":\"StatusCard\",\"title.text\":\"状态\",\"width\":\"200\",\"height\":\"88\"}",
        }));
        // 故意断绑
        Data(Invoke("ui.bind.set", new { id = "title", path = "quest.missing", property = "text" }));

        var before = Data(Invoke("ui.validate", new { width = 1280, height = 720 }));
        Assert.True(before.GetProperty("issueCount").GetInt32() >= 1);
        var codes = before.GetProperty("issues").EnumerateArray()
            .Select(i => i.GetProperty("code").GetString()).ToList();
        Assert.Contains("missing_binding", codes);

        // 自修：去掉坏绑定（覆盖为存在的占位路径后仍 missing——改为删节点重建无绑定）
        Data(Invoke("ui.node.remove", new { id = "title" }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "Text",
            id = "title",
            propertiesJson = "{\"text\":\"主线任务\",\"width\":\"200\",\"height\":\"32\"}",
        }));

        // 结构+绑定应干净（无 Engine 时无几何 issue）
        var after = Data(Invoke("ui.validate", new { width = 1280, height = 720 }));
        var afterCodes = after.GetProperty("issues").EnumerateArray()
            .Select(i => i.GetProperty("code").GetString()).ToList();
        Assert.DoesNotContain("missing_binding", afterCodes);
        Assert.DoesNotContain("structure", afterCodes);

        var savePath = Path.Combine(_root, "Content", "UI", "hud_game_t34.pui.json");
        var saved = Data(Invoke("ui.doc.save", new { path = savePath }));
        Assert.True(File.Exists(saved.GetProperty("path").GetString()!));

        UiEditorState.Close();
        Data(Invoke("ui.doc.open", new { path = savePath }));
        var info = Data(Invoke("ui.doc.info", new { }));
        Assert.Equal("hud_game_t34", info.GetProperty("name").GetString());
        Assert.True(info.GetProperty("nodeCount").GetInt32() >= 3);
    }

    [Fact]
    public void IndustrialBoard_CliGenerate_WithAnchor3d_Persists()
    {
        Data(Invoke("ui.doc.create", new { name = "hud_industrial_t34" }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "LineChart",
            id = "trend",
            propertiesJson = "{\"width\":\"320\",\"height\":\"120\"}",
        }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "Gauge",
            id = "pressure",
            propertiesJson = "{\"value\":\"0.6\",\"width\":\"96\",\"height\":\"96\"}",
        }));
        Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "StatusBadge",
            id = "alarm",
            propertiesJson = "{\"text\":\"告警\",\"width\":\"80\",\"height\":\"28\"}",
        }));
        Data(Invoke("ui.node.add", new { parentId = "root", type = "Panel", id = "tagPump" }));
        Data(Invoke("ui.anchor3d.attach", new
        {
            id = "tagPump",
            entityGuid = "00000000-0000-0000-0000-0000000000aa",
            worldX = 2.0,
            worldY = 1.0,
            worldZ = 0.0,
            avoidGroup = 1,
        }));

        var path = Path.Combine(_root, "Content", "UI", "hud_industrial_t34.pui.json");
        Data(Invoke("ui.doc.save", new { path }));
        var json = File.ReadAllText(path);
        Assert.Contains("WorldAnchor", json);
        Assert.Contains("LineChart", json);
        Assert.Contains("tagPump", json);

        var (doc, err) = UiDocument.Load(json);
        Assert.Null(err);
        Assert.NotNull(doc);
        Assert.Empty(doc!.Validate());
    }

    [Fact]
    public void Validate_DetectsTruncateWithInjectedGeometryPath()
    {
        // 纯 UiValidate 几何（不经 Engine）：窄框长中文
        var doc = new UiDocument
        {
            Name = "truncate_probe",
            Root = new UiNode
            {
                Id = "root",
                Type = "Panel",
                Children =
                {
                    new UiNode
                    {
                        Id = "longCn",
                        Type = "Text",
                        Properties = { ["text"] = "超长中文标题会被截断检测" },
                    },
                },
            },
        };
        var issues = UiValidate.Run(doc, new UiValidate.Options
        {
            WidthPx = 1280,
            HeightPx = 720,
            ApproxCharWidthPx = 10f,
            GetRect = id => id == "longCn" ? (8f, 8f, 40f, 20f) : (0f, 0f, 1280f, 720f),
        });
        Assert.Contains(issues, i => i.Code == "truncate" && i.NodeId == "longCn");
    }
}
