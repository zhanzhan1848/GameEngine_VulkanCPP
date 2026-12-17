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
using PrimalEditor_Avalonia.Native.Importers;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

public abstract class PrimalScanImportFixture : IDisposable
{
    private readonly TemporaryProject _temp = new();
    protected Project Project { get; }
    protected readonly Scene Scene = new("Main");
    protected WorldEditorViewModel Editor => EditorServices.WorldEditorOverride!;

    protected PrimalScanImportFixture()
    {
        Project = Project.CreateNew("ScanImportTest", _temp.Path);
        Project.Scenes.Add(Scene);
        EditorServices.WorldEditorOverride = new WorldEditorViewModel { Project = Project, ActiveScene = Scene };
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
        const string name = "demo-studiodesk-r2";
        await Invoke(commands, "scan.export-demo", package);

        var first = await Invoke(commands, "scan.import", package);
        Assert.False(first.GetProperty("reused").GetBoolean());
        var unpack = Path.Combine(Project.ContentPath, "Scans", name);
        Assert.Equal(unpack, Path.Combine(Project.ContentPath, first.GetProperty("unpackDir").GetString()!));
        Assert.True(File.Exists(Path.Combine(unpack, "model.glb")));

        var model = Assert.Single(Scene.Entities, e => e.Name == name);
        var mesh = Assert.Single(model.Components.OfType<MeshRendererComponent>());
        var assetGuid = mesh.MeshGuid.Value;
        Assert.NotEqual(Guid.Empty, assetGuid);
        Assert.Equal(assetGuid, first.GetProperty("meshAssetGuid").GetGuid());
        var asset = Assert.IsType<AssetInfo>(AssetRegistry.GetByGuid(assetGuid));
        Assert.Equal(Path.Combine(unpack, "model", "model.model.json"), asset.FullPath);
        Assert.Equal(asset.FullPath, first.GetProperty("meshAsset").GetString());
        Assert.True(File.Exists(asset.FullPath));
        Assert.Single(Scene.Entities, e => e.Name == "ScanPointLight");
        Assert.Single(Scene.Entities, e => e.Name == "ScanCamera");
        var originalEntities = Scene.Entities.ToArray();

        var second = await Invoke(commands, "scan.import", package);
        Assert.True(second.GetProperty("reused").GetBoolean());
        Assert.Equal(first.GetProperty("unpackDir").GetString(), second.GetProperty("unpackDir").GetString());
        Assert.Equal(originalEntities, Scene.Entities.ToArray());
        Assert.Equal(assetGuid, Assert.Single(model.Components.OfType<MeshRendererComponent>()).MeshGuid.Value);
        Assert.Same(asset, AssetRegistry.GetByGuid(assetGuid));
        return asset.FullPath;
    }
}

public sealed class PrimalScanImportCommandTests : PrimalScanImportFixture
{
    private static Task<ImportedAsset> WriteTestModel(ImportRequest request)
    {
        Assert.False(request.LoadMeshIntoRuntime);
        Assert.Equal(Path.Combine(request.DestinationDir, "model.glb"), request.SourcePath);
        var sidecar = Path.Combine(request.DestinationDir, "model", "model.model.json");
        new ModelSidecar { Mesh = "model.mesh" }.Save(sidecar);
        File.WriteAllBytes(ModelSidecar.SiblingMeshPath(sidecar), new byte[] { 1 });
        return Task.FromResult(new ImportedAsset
        {
            SourcePath = request.SourcePath, DestinationPath = sidecar, Type = AssetType.Model, Success = true,
        });
    }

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
            return WriteTestModel(request);
        });

        var sidecar = await ImportAndVerifyReuse(commands);
        Assert.Equal(1, imports);
        var entities = Scene.Entities.ToArray();
        File.Delete(ModelSidecar.SiblingMeshPath(sidecar));
        Assert.True((await Invoke(commands, "scan.import", "studiodesk.primalscan")).GetProperty("reused").GetBoolean());
        Assert.True(File.Exists(ModelSidecar.SiblingMeshPath(sidecar)));
        Assert.Equal(2, imports);
        Assert.Equal(entities, Scene.Entities.ToArray());
    }

    [Fact]
    public async Task Import_UpgradesOriginalR1BindingWithoutDuplicatingOrResettingEntities()
    {
        var oldDir = Path.Combine(Project.ContentPath, "Scans", "demo-studiodesk-r1");
        var originalPackage = Path.Combine(AppContext.BaseDirectory, "Fixtures", "scans", "studiodesk-r1.primalscan");
        var original = PrimalScanReader.ValidateAndUnpack(originalPackage, oldDir);
        Assert.Equal(PrimalScanWriter.DegenerateDemoGlbSha256, original.Manifest.Files.Single(f => f.Path == "model.glb").Sha256);
        var sidecar = Path.Combine(oldDir, "model", "model.model.json");
        new ModelSidecar { Mesh = "model.mesh" }.Save(sidecar);
        var oldGuid = new AssetGuid(AssetRegistry.Register(sidecar)!.Guid);
        var renderer = new MeshRendererComponent { MeshGuid = oldGuid };
        var renamed = new GameEntity("My desk");
        renamed.Components.Add(new Transform { PositionX = 3.5f });
        renamed.Components.Add(renderer);
        Editor.AddEntity(renamed);
        Editor.AddEntity(new GameEntity("My light"));
        Editor.AddEntity(new GameEntity("My camera"));
        var entities = Scene.Entities.ToArray();
        var commands = new PrimalScanCommands(WriteTestModel);
        var rejected = await Assert.ThrowsAsync<CliError>(() => commands.Import(originalPackage));
        Assert.Contains("r1", rejected.Message);
        await Invoke(commands, "scan.export-demo", "fixed.primalscan");
        var result = await Invoke(commands, "scan.import", "fixed.primalscan");
        Assert.Equal(1, result.GetProperty("upgradedFromRevision").GetInt32());
        Assert.Equal("My desk", renamed.Name);
        Assert.Equal(3.5f, renamed.GetTransform()!.PositionX);
        Assert.Equal(entities, Scene.Entities.ToArray());
        var newGuid = renderer.MeshGuid;
        Assert.NotEqual(oldGuid, newGuid);
        Assert.Equal(newGuid.Value, result.GetProperty("meshAssetGuid").GetGuid());
        Assert.True((await Invoke(commands, "scan.import", "fixed.primalscan")).GetProperty("reused").GetBoolean());
        Editor.UndoRedo.Undo();
        Assert.Equal(oldGuid, renderer.MeshGuid);
        Editor.UndoRedo.Redo();
        Assert.Equal(newGuid, renderer.MeshGuid);
        Assert.Equal(entities, Scene.Entities.ToArray());
    }
}
