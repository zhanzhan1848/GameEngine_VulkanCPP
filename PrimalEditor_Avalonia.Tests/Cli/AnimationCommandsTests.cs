using System;
using System.IO;
using System.Text.Json;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

public sealed class AnimationCommandsTests : IDisposable
{
    private readonly string _root;
    private readonly Project _project;
    private readonly WorldEditorViewModel _worldEditor;

    public AnimationCommandsTests()
    {
        _root = Path.Combine(Path.GetTempPath(), "primal-anim-cli-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(_root);
        _project = Project.CreateNew("AnimCliTest", _root);
        var scene = new Scene("Main");
        _project.Scenes.Add(scene);
        _worldEditor = new WorldEditorViewModel { Project = _project, ActiveScene = scene };
        EditorServices.WorldEditorOverride = _worldEditor;
    }

    public void Dispose()
    {
        EditorServices.WorldEditorOverride = null;
        try { Directory.Delete(_root, recursive: true); } catch { /* ignore */ }
    }

    private static CliResponse Invoke(string verb, object? p = null)
    {
        var reg = new CliCommandRegistry();
        reg.Register(new AnimationCommands());
        var req = new CliRequest
        {
            Id = "t",
            Verb = verb,
            Params = JsonSerializer.SerializeToElement(p ?? new { }),
        };
        return reg.InvokeAsync(req).GetAwaiter().GetResult();
    }

    private static JsonElement Data(CliResponse resp)
    {
        Assert.True(resp.Ok, $"expected ok, got {resp.Error?.Code}: {resp.Error?.Message}");
        Assert.True(resp.Data.HasValue);
        return resp.Data!.Value;
    }

    [Fact]
    public void RigProfileSet_And_Inspect_RoundTrip()
    {
        var set = Data(Invoke("rig.profile.set", new
        {
            path = "Content/Rigs/hero.prig.json",
            alias = "right_hand",
            joint = "mixamorig:RightHand",
        }));
        Assert.Equal(1, set.GetProperty("semanticJointCount").GetInt32());

        var insp = Data(Invoke("rig.inspect", new { path = "Content/Rigs/hero.prig.json" }));
        Assert.Equal("mixamorig:RightHand",
            insp.GetProperty("semanticJoints").GetProperty("right_hand").GetString());
    }

    [Fact]
    public void AnimLayerAdd_EventAdd_And_Validate_Passes()
    {
        Data(Invoke("rig.profile.set", new
        {
            path = "Content/Rigs/hero.prig.json",
            alias = "upper_arm",
            joint = "arm_r",
        }));

        Data(Invoke("anim.layer.add", new
        {
            path = "Content/Anim/hero.panim.json",
            name = "wave",
            clipIndex = 1,
            mode = "override",
            weight = 0.5f,
            mask = "upper_arm",
        }));

        Data(Invoke("anim.event.add", new
        {
            path = "Content/Anim/hero.panim.json",
            time = 0.25f,
            name = "hand_apex",
        }));

        var val = Data(Invoke("anim.validate", new
        {
            path = "Content/Anim/hero.panim.json",
            rigPath = "Content/Rigs/hero.prig.json",
        }));
        Assert.True(val.GetProperty("ok").GetBoolean());
        Assert.Equal(0, val.GetProperty("issueCount").GetInt32());
    }

    [Fact]
    public void AnimValidate_DetectsUnknownMaskJoint_And_InvalidMode()
    {
        Data(Invoke("rig.profile.set", new
        {
            path = "Content/Rigs/hero.prig.json",
            alias = "upper_arm",
            joint = "arm_r",
        }));

        var badPath = Path.Combine(_root, "Content", "Anim", "bad.panim.json");
        Directory.CreateDirectory(Path.GetDirectoryName(badPath)!);
        File.WriteAllText(badPath, """
        {
          "schemaVersion": 1,
          "baseClipIndex": 0,
          "layers": [
            { "name": "bad_layer", "clipIndex": 0, "mode": "multiply", "weight": 2.0, "mask": ["ghost_bone"] }
          ],
          "events": [
            { "time": -0.5, "name": "bad_evt" }
          ]
        }
        """);

        var val = Data(Invoke("anim.validate", new
        {
            path = badPath,
            rigPath = "Content/Rigs/hero.prig.json",
        }));
        Assert.False(val.GetProperty("ok").GetBoolean());
        Assert.True(val.GetProperty("issueCount").GetInt32() >= 4);
    }
}
