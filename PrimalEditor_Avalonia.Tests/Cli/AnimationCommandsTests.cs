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

    private string WriteProjectFile(string relative, string content)
    {
        var full = Path.Combine(_project.Path, relative);
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        File.WriteAllText(full, content);
        return full;
    }

    private const string RigWithArmChain = """
    {
      "schemaVersion": 1,
      "skeletonPath": "",
      "semanticJoints": { "upper_arm": "arm_r" },
      "ikChains": [ { "name": "arm_r", "joints": ["a", "b", "c"], "solver": "twoBone" } ],
      "lookAts": []
    }
    """;

    [Fact]
    public void AnimIk_Workflow_UpgradesToV2_SortsKeys_AndValidates()
    {
        WriteProjectFile("Content/Rigs/arm.prig.json", RigWithArmChain);
        const string panim = "Content/Anim/arm.panim.json";
        const string rig = "Content/Rigs/arm.prig.json";

        var add = Data(Invoke("anim.ik.add", new { path = panim, name = "hand_ik", chain = "arm_r", weight = 1f, pole = "0,1,0" }));
        Assert.Equal(2, add.GetProperty("schemaVersion").GetInt32());
        Assert.True(add.GetProperty("schemaUpgraded").GetBoolean());

        // 乱序写入：t=1 先于 t=0；同 t 再次写入应更新而非新增
        Data(Invoke("anim.ik.key.add", new { path = panim, layer = "hand_ik", time = 1f, x = 0f, y = 1.5f, z = 0f }));
        Data(Invoke("anim.ik.key.add", new { path = panim, layer = "hand_ik", time = 0f, x = 1f, y = 1f, z = 0f }));
        var dup = Data(Invoke("anim.ik.key.add", new { path = panim, layer = "hand_ik", time = 0f, x = 1f, y = 1f, z = 0f, weight = 0.5f }));
        Assert.Equal(2, dup.GetProperty("keyCount").GetInt32());

        var cf = Data(Invoke("anim.crossfade.set", new { path = panim, to = 1, toTime = 0f, alpha = 0.5f }));
        Assert.Equal(2, cf.GetProperty("schemaVersion").GetInt32());

        var val = Data(Invoke("anim.validate", new { path = panim, rigPath = rig }));
        Assert.True(val.GetProperty("ok").GetBoolean(), val.ToString());

        using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(_project.Path, panim)));
        var root = doc.RootElement;
        Assert.Equal(2, root.GetProperty("schemaVersion").GetInt32());
        Assert.Equal(0.5f, root.GetProperty("crossfade").GetProperty("alpha").GetSingle());
        var layer = root.GetProperty("layers")[0];
        Assert.Equal("ik", layer.GetProperty("kind").GetString());
        Assert.Equal("arm_r", layer.GetProperty("chain").GetString());
        var targets = layer.GetProperty("target");
        Assert.Equal(2, targets.GetArrayLength());
        Assert.Equal(0f, targets[0].GetProperty("time").GetSingle());
        Assert.Equal(0.5f, targets[0].GetProperty("weight").GetSingle());
        Assert.Equal(1f, targets[1].GetProperty("time").GetSingle());
    }

    [Fact]
    public void AnimLayerAdd_V1Document_StaysV1_WithoutIkFields()
    {
        Data(Invoke("anim.layer.add", new { path = "Content/Anim/v1.panim.json", name = "wave", clipIndex = 1, weight = 0.5f }));
        Data(Invoke("anim.event.add", new { path = "Content/Anim/v1.panim.json", time = 0.25f, name = "hand_apex" }));

        var text = File.ReadAllText(Path.Combine(_project.Path, "Content/Anim/v1.panim.json"));
        using var doc = JsonDocument.Parse(text);
        Assert.Equal(1, doc.RootElement.GetProperty("schemaVersion").GetInt32());
        Assert.DoesNotContain("crossfade", text);
        Assert.DoesNotContain("\"kind\"", text);
        Assert.DoesNotContain("\"chain\"", text);
        Assert.DoesNotContain("\"target\"", text);
    }

    [Fact]
    public void AnimIk_RejectsLayerKindConflicts()
    {
        Data(Invoke("anim.layer.add", new { path = "Content/Anim/k.panim.json", name = "wave", clipIndex = 1 }));
        var fkClash = ExpectError("anim.ik.add", new { path = "Content/Anim/k.panim.json", name = "wave", chain = "arm_r" });
        Assert.Equal(CliErrorCodes.InvalidParams, fkClash.Code);

        Data(Invoke("anim.ik.add", new { path = "Content/Anim/k.panim.json", name = "hand_ik", chain = "arm_r" }));
        var ikClash = ExpectError("anim.layer.add", new { path = "Content/Anim/k.panim.json", name = "hand_ik", clipIndex = 0 });
        Assert.Equal(CliErrorCodes.InvalidParams, ikClash.Code);

        var keyOnFk = ExpectError("anim.ik.key.add", new { path = "Content/Anim/k.panim.json", layer = "wave", time = 0f, x = 0f, y = 0f, z = 0f });
        Assert.Equal(CliErrorCodes.InvalidParams, keyOnFk.Code);

        var keyMissing = ExpectError("anim.ik.key.add", new { path = "Content/Anim/k.panim.json", layer = "nope", time = 0f, x = 0f, y = 0f, z = 0f });
        Assert.Equal(CliErrorCodes.NotFound, keyMissing.Code);

        var poleBad = ExpectError("anim.ik.add", new { path = "Content/Anim/k.panim.json", name = "p", chain = "arm_r", pole = "0,NaN,1" });
        Assert.Equal(CliErrorCodes.InvalidParams, poleBad.Code);
    }

    [Fact]
    public void AnimCrossfade_SetAndClear_RoundTrip()
    {
        const string panim = "Content/Anim/cf.panim.json";
        var set = Data(Invoke("anim.crossfade.set", new { path = panim, to = 2, toTime = 0.5f, alpha = 0.25f }));
        Assert.Equal(2, set.GetProperty("schemaVersion").GetInt32());

        var bad = ExpectError("anim.crossfade.set", new { path = panim, to = 0, alpha = 1.5f });
        Assert.Equal(CliErrorCodes.InvalidParams, bad.Code);

        var cleared = Data(Invoke("anim.crossfade.clear", new { path = panim }));
        Assert.True(cleared.GetProperty("cleared").GetBoolean());
        Assert.DoesNotContain("crossfade", File.ReadAllText(Path.Combine(_project.Path, panim)));

        var again = Data(Invoke("anim.crossfade.clear", new { path = panim }));
        Assert.False(again.GetProperty("cleared").GetBoolean());
    }

    [Fact]
    public void AnimValidate_V1WithIkFields_AndUnknownChain_AreReported()
    {
        WriteProjectFile("Content/Rigs/arm.prig.json", RigWithArmChain);
        var v1 = WriteAbs("Content/Anim/v1ik.panim.json", """
        { "schemaVersion": 1, "layers": [ { "name": "x", "kind": "ik", "chain": "arm_r",
          "target": [ { "time": 0, "x": 0, "y": 0, "z": 0 } ] } ] }
        """);
        var v1Val = Data(Invoke("anim.validate", new { path = v1 }));
        Assert.False(v1Val.GetProperty("ok").GetBoolean());
        Assert.Contains(v1Val.GetProperty("issues").EnumerateArray(),
            i => i.GetProperty("code").GetString() == "anim.layer_kind_version");

        var ghost = Data(Invoke("anim.ik.add", new { path = "Content/Anim/ghost.panim.json", name = "g", chain = "ghost_chain" }));
        Assert.Equal(2, ghost.GetProperty("schemaVersion").GetInt32());
        var ghostVal = Data(Invoke("anim.validate", new { path = "Content/Anim/ghost.panim.json", rigPath = "Content/Rigs/arm.prig.json" }));
        Assert.False(ghostVal.GetProperty("ok").GetBoolean());
        Assert.Contains(ghostVal.GetProperty("issues").EnumerateArray(),
            i => i.GetProperty("code").GetString() == "anim.ik_chain_unknown");
    }

    [Fact]
    public void AnimExportGltf_IkLayer_RequiresRig_AndKnownChain()
    {
        var skel = WriteAbs("Content/Cooked/hero.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/hero.anims", "placeholder");
        WriteProjectFile("Content/Rigs/arm.prig.json", RigWithArmChain);
        var layers = WriteAbs("Content/Anim/ik_export.panim.json", """
        { "schemaVersion": 2, "layers": [ { "name": "hand_ik", "kind": "ik", "chain": "arm_r",
          "target": [ { "time": 0, "x": 1, "y": 1, "z": 0 } ] } ] }
        """);
        var outPath = Path.Combine(_root, "Export", "ik.gltf");

        var noRig = ExpectError("anim.export_gltf", new { skeletonPath = skel, animsPath = anims, layersPath = layers, outPath });
        Assert.Equal(CliErrorCodes.InvalidParams, noRig.Code);

        var rigMissing = ExpectError("anim.export_gltf", new
        {
            skeletonPath = skel, animsPath = anims, layersPath = layers, outPath,
            rigPath = "Content/Rigs/none.prig.json",
        });
        Assert.Equal(CliErrorCodes.NotFound, rigMissing.Code);

        var ghostLayers = WriteAbs("Content/Anim/ghost_export.panim.json", """
        { "schemaVersion": 2, "layers": [ { "name": "hand_ik", "kind": "ik", "chain": "ghost",
          "target": [ { "time": 0, "x": 1, "y": 1, "z": 0 } ] } ] }
        """);
        var ghost = ExpectError("anim.export_gltf", new
        {
            skeletonPath = skel, animsPath = anims, layersPath = ghostLayers, outPath,
            rigPath = "Content/Rigs/arm.prig.json",
        });
        Assert.Equal(CliErrorCodes.InvalidParams, ghost.Code);
        Assert.False(File.Exists(outPath));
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

    private const string KinematicLayersV1 = """{ "schemaVersion": 1, "baseClipIndex": 0, "layers": [], "events": [] }""";

    [Fact]
    public void AnimValidate_WithoutKinematicInputs_KeepsLegacyShape()
    {
        var layers = WriteAbs("Content/Anim/legacy.panim.json", KinematicLayersV1);
        var data = Data(Invoke("anim.validate", new { path = layers }));
        Assert.True(data.GetProperty("ok").GetBoolean());
        Assert.False(data.TryGetProperty("kinematic", out _), "kinematic must be absent unless requested");
    }

    [Fact]
    public void AnimValidate_Kinematic_RequiresBothSkeletonAndAnims()
    {
        var layers = WriteAbs("Content/Anim/pair.panim.json", KinematicLayersV1);
        var skel = WriteAbs("Content/Cooked/pair.skel", "placeholder");
        Assert.Equal(CliErrorCodes.InvalidParams,
            ExpectError("anim.validate", new { path = layers, skeletonPath = skel }).Code);
        Assert.Equal(CliErrorCodes.InvalidParams,
            ExpectError("anim.validate", new { path = layers, animsPath = skel }).Code);
    }

    [Fact]
    public void AnimValidate_Kinematic_InvalidParams_AreRejectedBeforeEngine()
    {
        var layers = WriteAbs("Content/Anim/bad_k.panim.json", KinematicLayersV1);
        var skel = WriteAbs("Content/Cooked/bad_k.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/bad_k.anims", "placeholder");
        var cases = new (string Name, object Params)[]
        {
            ("fps=0", new { path = layers, skeletonPath = skel, animsPath = anims, fps = 0f }),
            ("fps=300", new { path = layers, skeletonPath = skel, animsPath = anims, fps = 300f }),
            ("clipIndex=-1", new { path = layers, skeletonPath = skel, animsPath = anims, clipIndex = -1 }),
            ("speed=0", new { path = layers, skeletonPath = skel, animsPath = anims, maxAngularSpeedDegPerSec = 0f }),
            ("speed<0", new { path = layers, skeletonPath = skel, animsPath = anims, maxAngularSpeedDegPerSec = -5f }),
            ("tolerance<0", new { path = layers, skeletonPath = skel, animsPath = anims, limitToleranceDeg = -0.1f }),
        };
        foreach (var (name, p) in cases)
        {
            var err = ExpectError("anim.validate", p);
            Assert.True(err.Code == CliErrorCodes.InvalidParams, $"{name}: got {err.Code}");
        }
    }

    [Fact]
    public void AnimValidate_Kinematic_MissingCookedInputs_ReturnNotFound()
    {
        var layers = WriteAbs("Content/Anim/missing_k.panim.json", KinematicLayersV1);
        var err = ExpectError("anim.validate", new
        {
            path = layers,
            skeletonPath = Path.Combine(_root, "Content", "Cooked", "none.skel"),
            animsPath = Path.Combine(_root, "Content", "Cooked", "none.anims"),
        });
        Assert.Equal(CliErrorCodes.NotFound, err.Code);
    }

    [Fact]
    public void AnimValidate_Kinematic_IkLayerRequiresRig()
    {
        var layers = WriteAbs("Content/Anim/ik_k.panim.json", """
        { "schemaVersion": 2, "baseClipIndex": 0,
          "layers": [ { "name": "hand_ik", "kind": "ik", "chain": "arm", "weight": 1.0,
                        "target": [ { "time": 0, "x": 0, "y": 1, "z": 0 } ] } ],
          "events": [] }
        """);
        var skel = WriteAbs("Content/Cooked/ik_k.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/ik_k.anims", "placeholder");
        var err = ExpectError("anim.validate", new { path = layers, skeletonPath = skel, animsPath = anims });
        Assert.Equal(CliErrorCodes.InvalidParams, err.Code);
    }

    [Fact]
    public void AnimValidate_Kinematic_NativeGate_IsDeterministic()
    {
        // 占位字节不是合法 PRIMALSKEL1/PNS1：原生不可用 → NOT_READY；原生可用 → 引擎按输入解析失败拒绝（INVALID_PARAMS）。
        var layers = WriteAbs("Content/Anim/gate_k.panim.json", KinematicLayersV1);
        var skel = WriteAbs("Content/Cooked/gate_k.skel", "placeholder");
        var anims = WriteAbs("Content/Cooked/gate_k.anims", "placeholder");
        var err = ExpectError("anim.validate", new { path = layers, skeletonPath = skel, animsPath = anims });
        var expected = AnimGltfNative.Available ? CliErrorCodes.InvalidParams : CliErrorCodes.NotReady;
        Assert.Equal(expected, err.Code);
    }

    [Fact]
    public void AnimReimportRepair_InvalidRenames_ReturnInvalidParams()
    {
        var layers = WriteAbs("Content/Anim/rep.panim.json", KinematicLayersV1);
        var skel = WriteAbs("Content/Cooked/rep.skel", "placeholder");
        var gltf = WriteAbs("Export/rep.gltf", "{}");
        foreach (var renamesJson in new[] { "nope", "{}", "[1]", "{\"upper_arm\":3}", "{\"upper_arm\":\"\"}" })
        {
            var err = ExpectError("anim.reimport.repair", new { skeletonPath = skel, gltfPath = gltf, layersPath = layers, renamesJson });
            Assert.Equal(CliErrorCodes.InvalidParams, err.Code);
        }
        // 失败不写盘：分层文件保持原样
        Assert.Equal(KinematicLayersV1, File.ReadAllText(layers));
    }

    [Fact]
    public void AnimReimportRepair_MissingFiles_ReturnNotFound()
    {
        var err = ExpectError("anim.reimport.repair", new
        {
            skeletonPath = Path.Combine(_root, "Content", "Cooked", "none.skel"),
            gltfPath = Path.Combine(_root, "Export", "none.gltf"),
            layersPath = Path.Combine(_root, "Content", "Anim", "none.panim.json"),
            renamesJson = "{\"upper_arm\":\"UpperArm_R\"}",
        });
        Assert.Equal(CliErrorCodes.NotFound, err.Code);
    }

    [Fact]
    public void AnimReimportRepair_NativeGate_IsDeterministic()
    {
        // 占位字节不是合法 PRIMALSKEL1：原生不可用 → NOT_READY；原生可用 → 对账输入解析失败（INVALID_PARAMS），且不写盘。
        var layers = WriteAbs("Content/Anim/rep_gate.panim.json", KinematicLayersV1);
        var skel = WriteAbs("Content/Cooked/rep_gate.skel", "placeholder");
        var gltf = WriteAbs("Export/rep_gate.gltf", "{}");
        var err = ExpectError("anim.reimport.repair", new
        {
            skeletonPath = skel,
            gltfPath = gltf,
            layersPath = layers,
            renamesJson = "{\"upper_arm\":\"UpperArm_R\"}",
        });
        var expected = AnimGltfNative.Available ? CliErrorCodes.InvalidParams : CliErrorCodes.NotReady;
        Assert.Equal(expected, err.Code);
        Assert.Equal(KinematicLayersV1, File.ReadAllText(layers));
    }
}
