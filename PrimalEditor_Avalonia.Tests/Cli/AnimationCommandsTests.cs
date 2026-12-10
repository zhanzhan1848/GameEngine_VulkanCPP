using System;
using System.IO;
using System.Text.Json;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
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

    private string WriteAbs(string relative, string content)
    {
        var full = Path.Combine(_root, relative);
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        File.WriteAllText(full, content);
        return full;
    }

    private static CliErrorPayload ExpectError(string verb, object p)
    {
        var resp = Invoke(verb, p);
        Assert.False(resp.Ok, $"expected {verb} to fail");
        Assert.NotNull(resp.Error);
        return resp.Error!;
    }

    [Fact]
    public void AnimExportGltf_InvalidFps_ReturnsInvalidParams()
    {
        var skel = WriteAbs("Content/Cooked/hero.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/hero.anims", "placeholder");
        var outPath = Path.Combine(_root, "Export", "hero.gltf");

        // NaN/Infinity 无法经 JSON 协议传入（序列化即拒绝），命令内仍做有限性防御。
        foreach (var fps in new[] { 0f, -1f, 300f })
        {
            var err = ExpectError("anim.export_gltf", new { skeletonPath = skel, animsPath = anims, outPath, fps });
            Assert.Equal(CliErrorCodes.InvalidParams, err.Code);
        }
        Assert.False(File.Exists(outPath), "invalid params must not write output");
    }

    [Fact]
    public void AnimExportGltf_MissingCookedInputs_ReturnsNotFound()
    {
        var err = ExpectError("anim.export_gltf", new
        {
            skeletonPath = Path.Combine(_root, "Content", "Cooked", "none.skel"),
            animsPath = Path.Combine(_root, "Content", "Cooked", "none.anims"),
            outPath = Path.Combine(_root, "Export", "none.gltf"),
        });
        Assert.Equal(CliErrorCodes.NotFound, err.Code);
        Assert.False(string.IsNullOrWhiteSpace(err.Hint));
    }

    [Fact]
    public void AnimExportGltf_LayerWithErrors_BlockedBeforeEngine()
    {
        var skel = WriteAbs("Content/Cooked/hero.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/hero.anims", "placeholder");
        var layers = WriteAbs("Content/Anim/bad.panim.json", """
        { "schemaVersion": 1, "baseClipIndex": 0,
          "layers": [ { "name": "bad", "clipIndex": 0, "mode": "multiply", "weight": 0.5 } ],
          "events": [] }
        """);
        var err = ExpectError("anim.export_gltf", new
        {
            skeletonPath = skel,
            animsPath = anims,
            layersPath = layers,
            outPath = Path.Combine(_root, "Export", "bad.gltf"),
        });
        Assert.Equal(CliErrorCodes.InvalidParams, err.Code);
    }

    [Fact]
    public void AnimExportGltf_NativeGate_IsDeterministic()
    {
        // 占位字节不是合法 PRIMALSKEL1：原生不可用 → NOT_READY；原生可用 → 引擎拒绝（ENGINE_ERROR）。
        var skel = WriteAbs("Content/Cooked/hero.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/hero.anims", "placeholder");
        var err = ExpectError("anim.export_gltf", new
        {
            skeletonPath = skel,
            animsPath = anims,
            outPath = Path.Combine(_root, "Export", "gate.gltf"),
        });
        var expected = AnimGltfNative.Available ? CliErrorCodes.EngineError : CliErrorCodes.NotReady;
        Assert.Equal(expected, err.Code);
        Assert.False(File.Exists(Path.Combine(_root, "Export", "gate.gltf")));
    }

    [Fact]
    public void AnimReimportCheck_MissingGltf_ReturnsNotFound()
    {
        var skel = WriteAbs("Content/Cooked/hero.skel", "placeholder");
        var err = ExpectError("anim.reimport.check", new
        {
            skeletonPath = skel,
            gltfPath = Path.Combine(_root, "Export", "none.gltf"),
        });
        Assert.Equal(CliErrorCodes.NotFound, err.Code);
    }
}
