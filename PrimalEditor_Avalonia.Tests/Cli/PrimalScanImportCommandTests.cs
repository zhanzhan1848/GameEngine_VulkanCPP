using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>
/// scan.import 编辑器接线验收（M2）：真实 WorldEditorViewModel + UndoRedo 栈，
/// 导入已知模型包 → 实体（模型/灯/相机）落场景 → 重复导入复用。
/// </summary>
public sealed class PrimalScanImportCommandTests : IDisposable
{
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "primalscan_import_tests", Guid.NewGuid().ToString("N"));
    private readonly Project _project;
    private readonly Scene _scene;
    private readonly WorldEditorViewModel _worldEditor;

    public PrimalScanImportCommandTests()
    {
        Directory.CreateDirectory(_dir);
        _project = Project.CreateNew("ScanImportTest", Path.Combine(_dir, "project"));
        _scene = new Scene("Main");
        _project.Scenes.Add(_scene);
        _worldEditor = new WorldEditorViewModel { Project = _project, ActiveScene = _scene };
        EditorServices.WorldEditorOverride = _worldEditor;
    }

    public void Dispose() => EditorServices.WorldEditorOverride = null;

    private static CliRequest Req(string verb, object? params_ = null) => new()
    {
        Id = "t",
        Verb = verb,
        Params = JsonSerializer.SerializeToElement(params_ ?? new { }),
    };

    private static CliResponse Invoke(string verb, object? params_ = null)
    {
        var registry = new CliCommandRegistry();
        registry.Register(new PrimalScanCommands());
        return registry.InvokeAsync(Req(verb, params_)).GetAwaiter().GetResult();
    }

    [Fact]
    public void ExportDemo_WritesPackageNextToProject()
    {
        var package = Path.Combine(_dir, "studiodesk.primalscan");
        var response = Invoke("scan.export-demo", new { path = package });
        Assert.True(response.Ok, response.Error?.Message);
        Assert.True(File.Exists(package));
    }

    [Fact]
    public void Import_CreatesEntities_AndDuplicateImportReuses()
    {
        var package = Path.Combine(_dir, "studiodesk.primalscan");
        Assert.True(Invoke("scan.export-demo", new { path = package }).Ok);

        var first = Invoke("scan.import", new { path = package });
        Assert.True(first.Ok, $"first import failed: {first.Error?.Code}: {first.Error?.Message}");
        Assert.Equal(false, first.Data!.Value.GetProperty("reused").GetBoolean());

        // 场景里有模型/灯/相机三实体。
        Assert.Contains(_scene.Entities, e => e.Name == "demo-studiodesk-r1");
        Assert.Contains(_scene.Entities, e => e.Name == "ScanPointLight");
        Assert.Contains(_scene.Entities, e => e.Name == "ScanCamera");

        // 解包落项目 Content 相对路径（移项目目录后随项目走）。
        Assert.StartsWith(Path.Combine(_project.ContentPath, "Scans", "demo-studiodesk-r1"),
            Path.GetFullPath(_scene.Entities[0].Name == "demo-studiodesk-r1"
                ? Path.Combine(_project.ContentPath, "Scans") : "/"), StringComparison.Ordinal);
        Assert.True(Directory.Exists(Path.Combine(_project.ContentPath, "Scans", "demo-studiodesk-r1")));

        var second = Invoke("scan.import", new { path = package });
        Assert.True(second.Ok, $"second import failed: {second.Error?.Code}: {second.Error?.Message}");
        Assert.Equal(true, second.Data!.Value.GetProperty("reused").GetBoolean());
        // 无重复实体：同名实体仍各只有一份。
        Assert.Equal(1, _scene.Entities.Count(e => e.Name == "demo-studiodesk-r1"));
        Assert.Equal(1, _scene.Entities.Count(e => e.Name == "ScanPointLight"));
    }
}
