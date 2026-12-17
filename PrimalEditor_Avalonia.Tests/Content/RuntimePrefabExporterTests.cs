using System;
using System.IO;
using System.Linq;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Content.Prefabs;
using PrimalEditor_Avalonia.GameProject;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Content;

[Collection("AssetRegistry")]
public sealed class RuntimePrefabExporterTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("WorldPrefab-").FullName;

    [Fact]
    public void CatalogShipsHierarchyAndLuaWithTheAuthoritativeAssetId()
    {
        var project = Project.CreateNew("Spawn", _root);
        Directory.CreateDirectory(project.ContentPath);
        Directory.CreateDirectory(Path.Combine(project.ContentPath, "Localization"));
        File.WriteAllText(Path.Combine(project.ContentPath, "Localization", "player-ui.json"), "{}");
        var script = Path.Combine(project.ContentPath, "moving.lua");
        File.WriteAllText(script, "return {}");
        AssetRegistry.Initialize(project.ContentPath, project.Path);
        var guard = new GameEntity("Guard");
        var child = new GameEntity("Hat") { Parent = guard, InheritParentTransform = true };
        guard.Children.Add(child);
        guard.Components.Add(new LuaScriptComponent { ScriptAssetGuid = new AssetGuid(AssetRegistry.Get(script)!.Guid) });
        var prefab = new PrefabDocument
        {
            Name = "Moving guard", Guid = new AssetGuid(Guid.NewGuid()), Entities = Serializer.ToEntityDocuments(new[] { guard })
        };
        var file = Path.Combine(project.ContentPath, "guard.prefab");
        PrefabSerializer.Write(file, prefab);
        AssetRegistry.Initialize(project.ContentPath, project.Path);
        var id = AssetRegistry.Get(file)!.Guid;
        Assert.Equal(prefab.Guid.Value, id);

        var scene = new Scene("Arena");
        project.Scenes.Add(scene);
        var output = Path.Combine(_root, "package");
        var path = RuntimeWorldExporter.Export(project, scene, output);
        var row = File.ReadLines(path).Single(line => line.StartsWith("prefab "));
        Assert.StartsWith($"prefab {id:D} ", row);
        Assert.EndsWith("\"Moving guard\"", row);
        var template = Path.Combine(output, row.Split('"')[1]);
        var rows = File.ReadAllLines(template);
        Assert.DoesNotContain(rows, line => line.StartsWith("player_ui "));
        Assert.Contains($"identity {guard.EntityGuid.Value:D}", rows);
        Assert.Contains($"transform_parent {guard.EntityGuid.Value:D}", rows);
        var dependency = rows.Single(line => line.StartsWith("script ")).Split('"')[1];
        File.Delete(script);
        Assert.Equal("return {}", File.ReadAllText(Path.Combine(Path.GetDirectoryName(template)!, dependency)));
        Assert.ThrowsAny<IOException>(() => RuntimeWorldExporter.Export(project, scene, output));
        Assert.Equal(row, File.ReadLines(path).Single(line => line.StartsWith("prefab ")));
    }

    public void Dispose()
    {
        AssetRegistry.Reset();
        Directory.Delete(_root, true);
    }
}
