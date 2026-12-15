using System;
using System.IO;
using System.Linq;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Entities;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>
/// SB3 — sim.soft.* CLI. Caps 查询不依赖 EngineDLL；add/set/remove/undo
/// 走真实 WorldEditor + UndoRedo（原生桥未加载时物化为 no-op）。
/// </summary>
public sealed class SoftBodyCliTests : IDisposable
{
    private readonly Project _project;
    private readonly Scene _scene;
    private readonly WorldEditorViewModel _worldEditor;
    private readonly GameEntity _entity;
    private readonly string _projectDir;

    public SoftBodyCliTests()
    {
        _projectDir = Path.Combine(Path.GetTempPath(), "soft-cli-test-" + Guid.NewGuid().ToString("N"));
        _project = Project.CreateNew("SoftCliTest", _projectDir);
        _scene = new Scene("Main");
        _project.Scenes.Add(_scene);
        _entity = new GameEntity("Cloth");
        _entity.Components.Add(new Transform());
        _scene.Entities.Add(_entity);
        _worldEditor = new WorldEditorViewModel { Project = _project, ActiveScene = _scene };
        EditorServices.WorldEditorOverride = _worldEditor;
    }

    public void Dispose()
    {
        EditorServices.WorldEditorOverride = null;
        try { Directory.Delete(_projectDir, recursive: true); } catch { /* best-effort */ }
    }

    private static CliRequest Req(string verb, object? params_ = null) => new()
    {
        Id = "t",
        Verb = verb,
        Params = System.Text.Json.JsonSerializer.SerializeToElement(params_ ?? new { }),
    };

    private CliResponse Invoke(string verb, object? params_ = null)
    {
        var registry = new CliCommandRegistry();
        registry.Register(new PhysicsCommands());
        registry.Register(new EntityCommands());
        registry.Register(new SceneCommands());
        return registry.InvokeAsync(Req(verb, params_)).GetAwaiter().GetResult();
    }

    [Fact]
    public void SoftCapabilities_WhenEngineUnloaded_ReturnsAvailableFalse()
    {
        var cmds = new PhysicsCommands();
        var result = cmds.SoftCapabilities();
        var json = System.Text.Json.JsonSerializer.Serialize(result);
        Assert.Contains("\"available\":false", json);
        Assert.Contains("engine_not_loaded", json);
    }

    [Fact]
    public void SoftAdd_Remove_Set_EachLandAsOneUndoStep()
    {
        var guid = _entity.EntityGuid.Value;

        var add = Invoke("sim.soft.add", new { entityGuid = guid, preset = "hanging_sheet" });
        Assert.True(add.Ok, add.Error?.Message);
        Assert.NotNull(_entity.GetComponent<SoftBodyComponent>());
        Assert.Equal(1, _worldEditor.UndoRedo.UndoStack.Count);

        var set = Invoke("sim.soft.set", new { entityGuid = guid, windWorldMps = new[] { 0.0, 0.0, 3.0 }, dampingPerS = 0.2 });
        Assert.True(set.Ok, set.Error?.Message);
        var soft = _entity.GetComponent<SoftBodyComponent>()!;
        Assert.Equal(3f, soft.WindWorldMpsZ);
        Assert.Equal(0.2f, soft.DampingPerS);
        Assert.Equal(2, _worldEditor.UndoRedo.UndoStack.Count);

        // Undo set → wind/damping restored; SoftBody still present
        var undoSet = Invoke("editor.undo");
        Assert.True(undoSet.Ok);
        soft = _entity.GetComponent<SoftBodyComponent>()!;
        Assert.Equal(0f, soft.WindWorldMpsZ);
        Assert.NotEqual(0.2f, soft.DampingPerS);
        Assert.Equal(1, _worldEditor.UndoRedo.UndoStack.Count);

        var remove = Invoke("sim.soft.remove", new { entityGuid = guid });
        Assert.True(remove.Ok, remove.Error?.Message);
        Assert.Null(_entity.GetComponent<SoftBodyComponent>());
        Assert.Equal(2, _worldEditor.UndoRedo.UndoStack.Count);

        // Undo remove → SoftBody restored
        var undoRemove = Invoke("editor.undo");
        Assert.True(undoRemove.Ok);
        Assert.NotNull(_entity.GetComponent<SoftBodyComponent>());

        // Undo add → SoftBody gone
        var undoAdd = Invoke("editor.undo");
        Assert.True(undoAdd.Ok);
        Assert.Null(_entity.GetComponent<SoftBodyComponent>());
        Assert.Equal(0, _worldEditor.UndoRedo.UndoStack.Count);
    }

    [Fact]
    public void SoftAdd_Duplicate_FailsInvalidParams()
    {
        var guid = _entity.EntityGuid.Value;
        Assert.True(Invoke("sim.soft.add", new { entityGuid = guid }).Ok);
        var dup = Invoke("sim.soft.add", new { entityGuid = guid });
        Assert.False(dup.Ok);
        Assert.Equal(CliErrorCodes.InvalidParams, dup.Error!.Code);
    }

    [Fact]
    public void SoftAdd_UnknownPreset_FailsInvalidParams()
    {
        var response = Invoke("sim.soft.add", new
        {
            entityGuid = _entity.EntityGuid.Value,
            preset = "rope",
        });
        Assert.False(response.Ok);
        Assert.Equal(CliErrorCodes.InvalidParams, response.Error!.Code);
    }

    [Fact]
    public void SoftOps_MissingEntity_FailsNotFound()
    {
        var missing = Guid.Parse("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee");
        foreach (var verb in new[] { "sim.soft.add", "sim.soft.remove", "sim.soft.set", "sim.soft.status", "sim.soft.reset" })
        {
            var response = Invoke(verb, new { entityGuid = missing });
            Assert.False(response.Ok);
            Assert.Equal(CliErrorCodes.NotFound, response.Error!.Code);
            Assert.False(string.IsNullOrWhiteSpace(response.Error.Hint));
        }
    }

    [Fact]
    public void SoftRemove_WithoutComponent_FailsInvalidParams()
    {
        var response = Invoke("sim.soft.remove", new { entityGuid = _entity.EntityGuid.Value });
        Assert.False(response.Ok);
        Assert.Equal(CliErrorCodes.InvalidParams, response.Error!.Code);
    }

    [Fact]
    public void SoftStatus_WithoutComponent_ReportsConfiguredFalse()
    {
        var response = Invoke("sim.soft.status", new { entityGuid = _entity.EntityGuid.Value });
        Assert.True(response.Ok, response.Error?.Message);
        var json = System.Text.Json.JsonSerializer.Serialize(response.Data);
        Assert.Contains("\"configured\":false", json);
        Assert.Contains("\"materialized\":false", json);
    }

    [Fact]
    public void SoftStatus_WithFallbackPolicy_ReportsReplayMarkerWithoutLiveSolve()
    {
        var guid = _entity.EntityGuid.Value;
        Assert.True(Invoke("sim.soft.add", new { entityGuid = guid }).Ok);
        Assert.True(Invoke("sim.soft.set", new { entityGuid = guid, fallbackPolicy = 2u }).Ok);
        var response = Invoke("sim.soft.status", new { entityGuid = guid });
        Assert.True(response.Ok, response.Error?.Message);
        var json = System.Text.Json.JsonSerializer.Serialize(response.Data);
        Assert.Contains("\"configured\":true", json);
        Assert.Contains("\"materialized\":false", json);
        Assert.Contains("\"fallback_policy\":2", json);
        Assert.Contains("\"runtime_mode\":\"cached_replay\"", json);
        Assert.Contains("\"realtime_solve\":false", json);
    }

    [Fact]
    public void SoftReset_WithoutMaterialize_FailsNotReady()
    {
        var guid = _entity.EntityGuid.Value;
        Assert.True(Invoke("sim.soft.add", new { entityGuid = guid }).Ok);
        var response = Invoke("sim.soft.reset", new { entityGuid = guid });
        Assert.False(response.Ok);
        Assert.Equal(CliErrorCodes.NotReady, response.Error!.Code);
        Assert.False(string.IsNullOrWhiteSpace(response.Error.Hint));
    }

    [Fact]
    public void SoftAdd_ThenSceneSave_RoundTripsSoftBodyOnDisk()
    {
        // A02 lite: CLI add → scene.save → LoadScene keeps SoftBody.
        var guid = _entity.EntityGuid.Value;
        Assert.True(Invoke("sim.soft.add", new { entityGuid = guid, preset = "catch_net" }).Ok);
        Assert.True(Invoke("scene.save").Ok);

        var scenePath = Path.Combine(_projectDir, "Scenes", _scene.Guid.Value + ".scene");
        Assert.True(File.Exists(scenePath), "scene file should land after scene.save");
        var restored = Serializer.LoadScene(scenePath)!;
        var soft = restored.Entities.Single(e => e.EntityGuid.Value == guid)
            .GetComponent<SoftBodyComponent>();
        Assert.NotNull(soft);
        Assert.Equal("catch_net", soft!.Preset);
    }

    [Fact]
    public void TwoSoftBodies_RemoveOne_DoesNotPolluteTheOther()
    {
        // SB3 gate: two SoftBody instances must not cross-contaminate document state.
        var other = new GameEntity("ClothB");
        other.Components.Add(new Transform());
        _scene.Entities.Add(other);
        var guidA = _entity.EntityGuid.Value;
        var guidB = other.EntityGuid.Value;

        Assert.True(Invoke("sim.soft.add", new { entityGuid = guidA, preset = "hanging_sheet" }).Ok);
        Assert.True(Invoke("sim.soft.add", new { entityGuid = guidB, preset = "catch_net" }).Ok);
        Assert.True(Invoke("sim.soft.set", new { entityGuid = guidA, fallbackPolicy = 1u }).Ok);
        Assert.True(Invoke("sim.soft.set", new { entityGuid = guidB, fallbackPolicy = 2u }).Ok);

        Assert.Equal("hanging_sheet", _entity.GetComponent<SoftBodyComponent>()!.Preset);
        Assert.Equal(1u, _entity.GetComponent<SoftBodyComponent>()!.FallbackPolicy);
        Assert.Equal("catch_net", other.GetComponent<SoftBodyComponent>()!.Preset);
        Assert.Equal(2u, other.GetComponent<SoftBodyComponent>()!.FallbackPolicy);

        Assert.True(Invoke("sim.soft.remove", new { entityGuid = guidA }).Ok);
        Assert.Null(_entity.GetComponent<SoftBodyComponent>());
        var softB = other.GetComponent<SoftBodyComponent>();
        Assert.NotNull(softB);
        Assert.Equal("catch_net", softB!.Preset);
        Assert.Equal(2u, softB.FallbackPolicy);

        var statusB = Invoke("sim.soft.status", new { entityGuid = guidB });
        Assert.True(statusB.Ok, statusB.Error?.Message);
        var json = System.Text.Json.JsonSerializer.Serialize(statusB.Data);
        Assert.Contains("\"configured\":true", json);
        Assert.Contains("\"fallback_policy\":2", json);
    }
}
