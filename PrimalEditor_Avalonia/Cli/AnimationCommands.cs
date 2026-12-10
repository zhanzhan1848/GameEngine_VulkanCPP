using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Nodes;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Animation;
using PrimalEditor_Avalonia.GameProject;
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
}
