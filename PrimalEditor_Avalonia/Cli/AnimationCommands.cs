using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Animation;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// character-animation S3-T3.2：rig.* 与 anim.* LLM 编排与确定性校验命令族。
/// 操作 .prig.json（RigProfile）与 .panim.json（AnimLayerDocument）。
/// </summary>
public sealed class AnimationCommands
{
    private static Project RequireProject()
    {
        var we = EditorServices.WorldEditor
            ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");
        return we.Project
            ?? throw CliError.NotReady("当前没有打开的项目", "先在编辑器中打开项目（editor.ping 查看 project 字段）");
    }

    private static string ResolvePath(Project project, string path)
    {
        if (Path.IsPathRooted(path)) return Path.GetFullPath(path);
        var root = string.IsNullOrWhiteSpace(project.Path) ? Environment.CurrentDirectory : project.Path;
        return Path.GetFullPath(Path.Combine(root, path));
    }

    [CliCommand("rig.inspect",
        Description = "检查 .prig.json（RigProfile）内容：返回 skeletonPath、语义别名映射、IK 链与 LookAt 列表。" +
                      "path 可为相对项目根或绝对路径；文件不存在或 JSON 非法时返回错误。",
        Example = """{"path":"Content/Rigs/hero.prig.json"}""")]
    public object RigInspect(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空");
        var project = RequireProject();
        var full = ResolvePath(project, path);
        if (!File.Exists(full))
            throw CliError.NotFound($"RigProfile '{path}'", "确认 .prig.json 路径存在");

        JsonNode? root;
        try { root = JsonNode.Parse(File.ReadAllText(full)); }
        catch (Exception ex) { throw CliError.InvalidParams($"JSON 解析失败: {ex.Message}"); }

        if (root is not JsonObject obj)
            throw CliError.InvalidParams(".prig.json 根节点必须为 JSON object");

        var aliases = new Dictionary<string, string>(StringComparer.Ordinal);
        if (obj["semanticJoints"] is JsonObject sj)
        {
            foreach (var kv in sj)
                if (kv.Value != null) aliases[kv.Key] = kv.Value.ToString();
        }

        var chains = new List<string>();
        if (obj["ikChains"] is JsonArray ic)
        {
            foreach (var item in ic)
                if (item is JsonObject co && co["name"] != null)
                    chains.Add(co["name"]!.ToString());
        }

        var lookAts = new List<string>();
        if (obj["lookAts"] is JsonArray la)
        {
            foreach (var item in la)
                if (item is JsonObject lo && lo["name"] != null)
                    lookAts.Add(lo["name"]!.ToString());
        }

        return new
        {
            path = full,
            schemaVersion = obj["schemaVersion"]?.GetValue<int>() ?? 1,
            skeletonPath = obj["skeletonPath"]?.ToString() ?? "",
            semanticJoints = aliases,
            ikChains = chains,
            lookAts = lookAts,
        };
    }

    [CliCommand("rig.profile.set",
        Description = "在 .prig.json 中新增或更新语义别名映射（alias → joint 骨名）。" +
                      "文件不存在时自动创建 schemaVersion=1 的最小 RigProfile。写盘后返回最新映射数。",
        Example = """{"path":"Content/Rigs/hero.prig.json","alias":"right_hand","joint":"mixamorig:RightHand"}""")]
    public object RigProfileSet(string path, string alias, string joint)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(alias) || string.IsNullOrWhiteSpace(joint))
            throw CliError.InvalidParams("path、alias、joint 均不能为空");

        var project = RequireProject();
        var full = ResolvePath(project, path);
        JsonObject obj;
        if (File.Exists(full))
        {
            try { obj = JsonNode.Parse(File.ReadAllText(full)) as JsonObject ?? new JsonObject(); }
            catch (Exception ex) { throw CliError.InvalidParams($"JSON 解析失败: {ex.Message}"); }
        }
        else
        {
            var dir = Path.GetDirectoryName(full);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            obj = new JsonObject
            {
                ["schemaVersion"] = 1,
                ["skeletonPath"] = "",
                ["semanticJoints"] = new JsonObject(),
                ["ikChains"] = new JsonArray(),
                ["lookAts"] = new JsonArray(),
            };
        }

        if (obj["semanticJoints"] is not JsonObject sj)
        {
            sj = new JsonObject();
            obj["semanticJoints"] = sj;
        }
        sj[alias.Trim()] = joint.Trim();

        File.WriteAllText(full, obj.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));
        return new
        {
            path = full,
            alias = alias.Trim(),
            joint = joint.Trim(),
            semanticJointCount = sj.Count,
        };
    }

    [CliCommand("anim.layer.add",
        Description = "向 .panim.json 新增或更新一个动画分层（Override/Additive + 骨骼遮罩）。" +
                      "文件不存在时自动创建 schemaVersion=1 文档。weight 单位 [0,1]，mode 为 override|additive，" +
                      "mask 为逗号分隔的关节名（可空表示全身）。",
        Example = """{"path":"Content/Anim/hero.panim.json","name":"wave_upper","clipIndex":1,"mode":"override","weight":0.75,"mask":"upper_arm,forearm"}""")]
    public object AnimLayerAdd(string path, string name, int clipIndex = 0, string mode = "override",
        float weight = 1f, string? mask = null)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(name))
            throw CliError.InvalidParams("path 和 name 不能为空");
        if (mode != "override" && mode != "additive")
            throw CliError.InvalidParams($"mode 必须为 override 或 additive（收到 '{mode}'）");
        if (float.IsNaN(weight) || float.IsInfinity(weight) || weight < 0f || weight > 1f)
            throw CliError.InvalidParams($"weight 必须在 [0,1] 范围内（收到 {weight}）");
        if (clipIndex < 0)
            throw CliError.InvalidParams("clipIndex 不能为负数");

        var project = RequireProject();
        var full = ResolvePath(project, path);
        AnimLayerDocument doc;
        if (File.Exists(full))
        {
            var (loaded, err) = AnimLayerDocument.Load(File.ReadAllText(full));
            if (loaded == null) throw CliError.InvalidParams($".panim.json 加载失败: {err}");
            doc = loaded;
        }
        else
        {
            var dir = Path.GetDirectoryName(full);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            doc = new AnimLayerDocument();
        }

        var maskList = string.IsNullOrWhiteSpace(mask)
            ? new List<string>()
            : mask.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries).ToList();

        var trimmedName = name.Trim();
        var existing = doc.Layers.FirstOrDefault(l => l.Name == trimmedName);
        if (existing != null)
        {
            existing.ClipIndex = clipIndex;
            existing.Mode = mode;
            existing.Weight = weight;
            existing.Mask = maskList;
        }
        else
        {
            doc.Layers.Add(new AnimLayerEntry
            {
                Name = trimmedName,
                ClipIndex = clipIndex,
                Mode = mode,
                Weight = weight,
                Mask = maskList,
            });
        }

        File.WriteAllText(full, doc.Serialize());
        return new
        {
            path = full,
            layer = trimmedName,
            layerCount = doc.Layers.Count,
        };
    }

    [CliCommand("anim.event.add",
        Description = "向 .panim.json 新增一个确定性动画事件（time 单位秒，须 >= 0）。文件不存在时自动创建。",
        Example = """{"path":"Content/Anim/hero.panim.json","time":0.5,"name":"foot_step"}""")]
    public object AnimEventAdd(string path, float time, string name)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(name))
            throw CliError.InvalidParams("path 和 name 不能为空");
        if (float.IsNaN(time) || float.IsInfinity(time) || time < 0f)
            throw CliError.InvalidParams($"time 须为有限非负数（收到 {time}）");

        var project = RequireProject();
        var full = ResolvePath(project, path);
        AnimLayerDocument doc;
        if (File.Exists(full))
        {
            var (loaded, err) = AnimLayerDocument.Load(File.ReadAllText(full));
            if (loaded == null) throw CliError.InvalidParams($".panim.json 加载失败: {err}");
            doc = loaded;
        }
        else
        {
            var dir = Path.GetDirectoryName(full);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            doc = new AnimLayerDocument();
        }

        doc.Events.Add(new AnimEventEntry { Time = time, Name = name.Trim() });
        File.WriteAllText(full, doc.Serialize());
        return new
        {
            path = full,
            eventCount = doc.Events.Count,
        };
    }

    [CliCommand("anim.validate",
        Description = "对 .panim.json 执行确定性约束自检（schema/layer mode/weight/重复名/事件时间；" +
                      "传入 rigPath 时额外校验 mask 关节是否在 RigProfile 已知关节/别名集中）。返回 ok 与结构化 issues。",
        Example = """{"path":"Content/Anim/hero.panim.json","rigPath":"Content/Rigs/hero.prig.json"}""")]
    public object AnimValidate(string path, string? rigPath = null)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空");
        var project = RequireProject();
        var full = ResolvePath(project, path);
        if (!File.Exists(full))
            throw CliError.NotFound($"AnimLayerDoc '{path}'", "确认 .panim.json 路径存在");

        var (doc, err) = AnimLayerDocument.Load(File.ReadAllText(full));
        if (doc == null)
        {
            return new
            {
                ok = false,
                path = full,
                issueCount = 1,
                issues = new[] { new AnimValidationIssue("anim.parse", "error", "root", err ?? "parse failed") },
            };
        }

        HashSet<string>? knownJoints = null;
        if (!string.IsNullOrWhiteSpace(rigPath))
        {
            var fullRig = ResolvePath(project, rigPath!);
            if (!File.Exists(fullRig))
                throw CliError.NotFound($"RigProfile '{rigPath}'", "确认 .prig.json 路径存在");
            var rigNode = JsonNode.Parse(File.ReadAllText(fullRig)) as JsonObject;
            knownJoints = new HashSet<string>(StringComparer.Ordinal);
            if (rigNode?["semanticJoints"] is JsonObject sj)
            {
                foreach (var kv in sj)
                {
                    knownJoints.Add(kv.Key);
                    if (kv.Value != null) knownJoints.Add(kv.Value.ToString());
                }
            }
        }

        var issues = AnimValidator.Validate(doc, knownJoints);
        return new
        {
            ok = issues.Count == 0,
            path = full,
            issueCount = issues.Count,
            issues,
        };
    }

    [CliCommand("anim.export_gltf",
        Description = "把 cooked 骨架（.skel）与动画容器（.anims）中第 clipIndex 个 clip 烘焙为标准 glTF 2.0（单文件，缓冲内嵌），" +
                      "供动画师精修。逐帧 FK 烘焙（FK 优先，IK 不烘入）；layersPath 可选，先经本地 error 级校验并由引擎按同一时间轴烘入分层。" +
                      "导出前内存自检：重导入姿态误差需 ≤ 1e-4，失败则不写盘。fps 单位 Hz，范围 (0,240]。" +
                      "原生引擎未加载时返回 NOT_READY。",
        Example = """{"skeletonPath":"Content/Cooked/hero.skel","animsPath":"Content/Cooked/hero.anims","clipIndex":0,"layersPath":"Content/Anim/hero.panim.json","fps":30,"outPath":"Export/hero_baked.gltf"}""")]
    public object AnimExportGltf(string skeletonPath, string animsPath, string outPath,
        int clipIndex = 0, string? layersPath = null, float fps = 30f)
    {
        if (string.IsNullOrWhiteSpace(skeletonPath) || string.IsNullOrWhiteSpace(animsPath) || string.IsNullOrWhiteSpace(outPath))
            throw CliError.InvalidParams("skeletonPath、animsPath、outPath 均不能为空");
        if (clipIndex < 0)
            throw CliError.InvalidParams("clipIndex 不能为负数");
        if (float.IsNaN(fps) || float.IsInfinity(fps) || fps <= 0f || fps > 240f)
            throw CliError.InvalidParams($"fps 必须在 (0, 240] 内（收到 {fps}）");

        var project = RequireProject();
        var fullSkeleton = ResolvePath(project, skeletonPath);
        var fullAnims = ResolvePath(project, animsPath);
        var fullOut = ResolvePath(project, outPath);
        if (!File.Exists(fullSkeleton))
            throw CliError.NotFound($"骨架文件 '{skeletonPath}'", "先通过 ContentTools 导入生成 cooked .skel（PRIMALSKEL1）");
        if (!File.Exists(fullAnims))
            throw CliError.NotFound($"动画容器 '{animsPath}'", "先通过 ContentTools 导入生成 cooked .anims（PNS1）");

        string? fullLayers = null;
        if (!string.IsNullOrWhiteSpace(layersPath))
        {
            fullLayers = ResolvePath(project, layersPath!);
            if (!File.Exists(fullLayers))
                throw CliError.NotFound($"AnimLayerDoc '{layersPath}'", "确认 .panim.json 路径存在");
            var (doc, err) = AnimLayerDocument.Load(File.ReadAllText(fullLayers));
            if (doc == null) throw CliError.InvalidParams($".panim.json 加载失败: {err}");
            var blocking = AnimValidator.Validate(doc).FirstOrDefault(i => i.Severity == "error");
            if (blocking != null)
                throw CliError.InvalidParams($"分层文件未通过校验: {blocking.Message}（{blocking.Code}）",
                    "先运行 anim.validate 修复全部 error 级问题后再导出");
        }

        if (!AnimGltfNative.Available)
            throw CliError.NotReady("原生引擎未加载（EngineDLL 不可用），无法烘焙导出",
                "在编辑器运行中调用；离线场景可使用 primal-engine 通道");

        var dir = Path.GetDirectoryName(fullOut);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var ok = AnimGltfNative.ExportBakedGltf(fullSkeleton, fullAnims, (uint)clipIndex, fullLayers, fps, fullOut,
            out var reportJson);
        var report = ParseReport(reportJson);
        if (!ok)
        {
            var message = report?["message"]?.ToString();
            if (string.IsNullOrEmpty(message))
            {
                var missing = report?["missingJoints"]?.AsArray().Count ?? 0;
                var repairs = report?["layerRepairs"]?.AsArray().Count ?? 0;
                message = $"重导入自检未通过（maxError={report?["maxError"]}, missingJoints={missing}, layerRepairs={repairs}）";
            }
            throw new CliError(CliErrorCodes.EngineError, $"烘焙导出失败: {message}",
                "查看失败原因；未写入任何文件");
        }

        return new
        {
            path = fullOut,
            ok = true,
            report,
        };
    }

    [CliCommand("anim.reimport.check",
        Description = "重导入对账（只读，不修改任何文件）：解析外部或编辑后的 glTF，对照骨架输出 missingJoints（骨架有而文件无）、" +
                      "extraNodes（文件有而骨架无）与 layerRepairs（图层遮罩关节在文件中缺失的修复表，图层本身保持不变）。" +
                      "ok=false 表示存在需人工处理的失配。原生引擎未加载时返回 NOT_READY。",
        Example = """{"skeletonPath":"Content/Cooked/hero.skel","gltfPath":"Export/hero_edited.gltf","layersPath":"Content/Anim/hero.panim.json"}""")]
    public object AnimReimportCheck(string skeletonPath, string gltfPath, string? layersPath = null)
    {
        if (string.IsNullOrWhiteSpace(skeletonPath) || string.IsNullOrWhiteSpace(gltfPath))
            throw CliError.InvalidParams("skeletonPath 与 gltfPath 不能为空");

        var project = RequireProject();
        var fullSkeleton = ResolvePath(project, skeletonPath);
        var fullGltf = ResolvePath(project, gltfPath);
        if (!File.Exists(fullSkeleton))
            throw CliError.NotFound($"骨架文件 '{skeletonPath}'", "先通过 ContentTools 导入生成 cooked .skel（PRIMALSKEL1）");
        if (!File.Exists(fullGltf))
            throw CliError.NotFound($"glTF 文件 '{gltfPath}'", "确认 .gltf 路径存在");

        string? fullLayers = null;
        if (!string.IsNullOrWhiteSpace(layersPath))
        {
            fullLayers = ResolvePath(project, layersPath!);
            if (!File.Exists(fullLayers))
                throw CliError.NotFound($"AnimLayerDoc '{layersPath}'", "确认 .panim.json 路径存在");
        }

        if (!AnimGltfNative.Available)
            throw CliError.NotReady("原生引擎未加载（EngineDLL 不可用），无法执行重导入对账",
                "在编辑器运行中调用；离线场景可使用 primal-engine 通道");

        var ok = AnimGltfNative.ReimportCheck(fullSkeleton, fullLayers, fullGltf, out var reportJson);
        return new
        {
            path = fullGltf,
            ok,
            report = ParseReport(reportJson),
        };
    }

    private static JsonNode? ParseReport(string reportJson)
    {
        try { return JsonNode.Parse(reportJson); }
        catch (JsonException) { return null; }
    }
}
