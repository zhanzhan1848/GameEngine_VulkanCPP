using System;
using System.Collections.Generic;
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

public sealed class UiCommandsTests : IDisposable
{
    private readonly string _root;
    private readonly Project _project;
    private readonly WorldEditorViewModel _worldEditor;

    public UiCommandsTests()
    {
        _root = Path.Combine(Path.GetTempPath(), "primal-ui-cli-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(_root);
        _project = Project.CreateNew("UiCliTest", _root);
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

    private static CliRequest Req(string verb, object? params_ = null) => new()
    {
        Id = "t",
        Verb = verb,
        Params = JsonSerializer.SerializeToElement(params_ ?? new { }),
    };

    private static CliResponse Invoke(string verb, object? params_ = null)
    {
        var registry = new CliCommandRegistry();
        registry.Register(new UiCommands());
        return registry.InvokeAsync(Req(verb, params_)).GetAwaiter().GetResult();
    }

    private static JsonElement Data(CliResponse response)
    {
        Assert.True(response.Ok, $"expected ok, got {response.Error?.Code}: {response.Error?.Message}");
        Assert.True(response.Data.HasValue);
        return response.Data!.Value;
    }

    [Fact]
    public void DocLifecycle_CreateSaveOpen_RoundTrips()
    {
        var created = Data(Invoke("ui.doc.create", new { name = "demo" }));
        Assert.Equal("demo", created.GetProperty("name").GetString());
        Assert.True(created.GetProperty("dirty").GetBoolean());

        var saved = Data(Invoke("ui.doc.save", new { }));
        var path = saved.GetProperty("path").GetString()!;
        Assert.True(File.Exists(path));
        Assert.False(UiEditorState.Dirty);

        UiEditorState.Close();
        var opened = Data(Invoke("ui.doc.open", new { path }));
        Assert.Equal("demo", opened.GetProperty("name").GetString());
        Assert.False(opened.GetProperty("dirty").GetBoolean());
    }

    [Fact]
    public void NodeAddSetBindRemove_AndValidateMissingBinding()
    {
        Data(Invoke("ui.doc.create", new { name = "hud" }));
        var added = Data(Invoke("ui.node.add", new
        {
            parentId = "root",
            type = "Text",
            id = "hp",
            propertiesJson = "{\"text\":\"?\",\"width\":\"80\",\"height\":\"24\"}",
        }));
        Assert.Equal("hp", added.GetProperty("id").GetString());

        Data(Invoke("ui.node.set", new
        {
            id = "hp",
            propertiesJson = "{\"text\":\"HP\"}",
        }));
        Data(Invoke("ui.bind.set", new { id = "hp", path = "player.health", property = "text" }));

        var val = Data(Invoke("ui.validate", new { width = 1280, height = 720 }));
        Assert.True(val.GetProperty("issueCount").GetInt32() >= 1);
        var codes = val.GetProperty("issues").EnumerateArray().Select(i => i.GetProperty("code").GetString()).ToList();
        Assert.Contains("missing_binding", codes);

        Data(Invoke("ui.node.remove", new { id = "hp" }));
        var info = Data(Invoke("ui.doc.info", new { }));
        Assert.Equal(1, info.GetProperty("nodeCount").GetInt32()); // root only
    }

    [Fact]
    public void Anchor3dAttach_SetsWorldAnchorProps()
    {
        Data(Invoke("ui.doc.create", new { name = "ind" }));
        Data(Invoke("ui.node.add", new { parentId = "root", type = "Panel", id = "tag1" }));
        var att = Data(Invoke("ui.anchor3d.attach", new
        {
            id = "tag1",
            entityGuid = "00000000-0000-0000-0000-000000000001",
            worldX = 1.0,
            worldY = 2.0,
            worldZ = 3.0,
            avoidGroup = 2,
        }));
        Assert.Equal("WorldAnchor", att.GetProperty("type").GetString());
        Assert.Equal("1", UiEditorState.Current!.Root.Children[0].Properties["worldX"]);
        Assert.Equal("2", UiEditorState.Current.Root.Children[0].Properties["avoidGroup"]);
    }

    [Fact]
    public void PreviewCapture_WithoutEngine_ReturnsNotReady()
    {
        Data(Invoke("ui.doc.create", new { name = "hud" }));
        var path = Path.Combine(_root, "preview.png");
        var response = Invoke("ui.preview.capture", new { path, width = 64, height = 64 });
        // 单测进程通常未加载 EngineDLL
        Assert.False(response.Ok);
        Assert.Equal(CliErrorCodes.NotReady, response.Error!.Code);
    }

    [Fact]
    public void NotOpen_ReturnsNotReady()
    {
        UiEditorState.Close();
        var response = Invoke("ui.doc.info", new { });
        Assert.False(response.Ok);
        Assert.Equal(CliErrorCodes.NotReady, response.Error!.Code);
    }
}
