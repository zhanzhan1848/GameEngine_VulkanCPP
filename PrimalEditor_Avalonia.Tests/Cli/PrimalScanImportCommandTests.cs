using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Threading.Tasks;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

public abstract class PrimalScanImportFixture : IDisposable
{
    private readonly TemporaryProject _temp = new();
    protected Project Project { get; }
    private readonly Scene _scene = new("Main");

    protected PrimalScanImportFixture()
    {
        Project = Project.CreateNew("ScanImportTest", _temp.Path);
        Project.Scenes.Add(_scene);
        EditorServices.WorldEditorOverride = new WorldEditorViewModel { Project = Project, ActiveScene = _scene };
        AssetRegistry.Initialize(Project.ContentPath, Project.Path);
    }

    public void Dispose()
    {
        EditorServices.WorldEditorOverride = null;
        AssetRegistry.Reset();
        _temp.Dispose();
    }

    protected static async Task<JsonElement> Invoke(PrimalScanCommands commands, string verb, string path)
    {
        var registry = new CliCommandRegistry();
        registry.Register(commands);
        var response = await registry.InvokeAsync(new CliRequest
        {
            Id = "t",
            Verb = verb,
            Params = JsonSerializer.SerializeToElement(new { path }),
        });
        Assert.True(response.Ok, $"{verb}: {response.Error?.Code}: {response.Error?.Message}");
        return response.Data!.Value;
    }

    protected async Task<string> ImportAndVerifyReuse(PrimalScanCommands commands)
    {
        const string package = "studiodesk.primalscan";
        const string name = "demo-studiodesk-r1";
        await Invoke(commands, "scan.export-demo", package);

        var first = await Invoke(commands, "scan.import", package);
        Assert.False(first.GetProperty("reused").GetBoolean());
        var unpack = Path.Combine(Project.ContentPath, "Scans", name);
        Assert.Equal(unpack, Path.Combine(Project.ContentPath, first.GetProperty("unpackDir").GetString()!));
        Assert.True(File.Exists(Path.Combine(unpack, "model.glb")));

        var model = Assert.Single(_scene.Entities, e => e.Name == name);
        var mesh = Assert.Single(model.Components.OfType<MeshRendererComponent>());
        var assetGuid = mesh.MeshGuid.Value;
        Assert.NotEqual(Guid.Empty, assetGuid);
        Assert.Equal(assetGuid, first.GetProperty("meshAssetGuid").GetGuid());
        var asset = Assert.IsType<AssetInfo>(AssetRegistry.GetByGuid(assetGuid));
        Assert.Equal(Path.Combine(unpack, "model", "model.model.json"), asset.FullPath);
        Assert.Equal(asset.FullPath, first.GetProperty("meshAsset").GetString());
        Assert.True(File.Exists(asset.FullPath));
        Assert.Single(_scene.Entities, e => e.Name == "ScanPointLight");
        Assert.Single(_scene.Entities, e => e.Name == "ScanCamera");
        var originalEntities = _scene.Entities.ToArray();

        var second = await Invoke(commands, "scan.import", package);
        Assert.True(second.GetProperty("reused").GetBoolean());
        Assert.Equal(first.GetProperty("unpackDir").GetString(), second.GetProperty("unpackDir").GetString());
        Assert.Equal(originalEntities, _scene.Entities.ToArray());
        Assert.Equal(assetGuid, Assert.Single(model.Components.OfType<MeshRendererComponent>()).MeshGuid.Value);
        Assert.Same(asset, AssetRegistry.GetByGuid(assetGuid));
        return asset.FullPath;
    }
}

public sealed class PrimalScanImportCommandTests : PrimalScanImportFixture
{
    [Fact]
    public async Task ExportDemo_WritesPackageNextToProject()
    {
        await Invoke(new PrimalScanCommands(), "scan.export-demo", "studiodesk.primalscan");
        Assert.True(File.Exists(Path.Combine(Project.Path, "studiodesk.primalscan")));
    }

    [Fact]
    public async Task Import_CreatesEntities_AndDuplicateImportReuses()
    {
        var imports = 0;
        var commands = new PrimalScanCommands(request =>
        {
            ++imports;
            Assert.False(request.LoadMeshIntoRuntime);
            Assert.Equal(Path.Combine(request.DestinationDir, "model.glb"), request.SourcePath);
            var sidecar = Path.Combine(request.DestinationDir, "model", "model.model.json");
            new ModelSidecar { Mesh = "model.mesh" }.Save(sidecar);
            return Task.FromResult(new ImportedAsset
            {
                SourcePath = request.SourcePath, DestinationPath = sidecar, Type = AssetType.Model, Success = true,
            });
        });

        await ImportAndVerifyReuse(commands);
        Assert.Equal(1, imports);
    }
}
