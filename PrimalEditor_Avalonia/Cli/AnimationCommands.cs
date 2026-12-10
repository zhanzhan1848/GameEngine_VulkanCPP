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

    private static AnimLayerDocument LoadOrNewDocument(string full)
    {
        if (!File.Exists(full))
        {
            var dir = Path.GetDirectoryName(full);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            return new AnimLayerDocument();
        }
        var (loaded, err) = AnimLayerDocument.Load(File.ReadAllText(full));
        return loaded ?? throw CliError.InvalidParams($".panim.json 加载失败: {err}");
    }

    private static AnimLayerDocument RequireDocument(string full, string path)
    {
        if (!File.Exists(full))
            throw CliError.NotFound($"AnimLayerDoc '{path}'", "确认 .panim.json 路径存在，或先用 anim.layer.add 创建");
        var (loaded, err) = AnimLayerDocument.Load(File.ReadAllText(full));
        return loaded ?? throw CliError.InvalidParams($".panim.json 加载失败: {err}");
    }

    private static (HashSet<string> Joints, HashSet<string> Chains) LoadRigIndex(Project project, string rigPath)
    {
        var fullRig = ResolvePath(project, rigPath);
        if (!File.Exists(fullRig))
            throw CliError.NotFound($"RigProfile '{rigPath}'", "确认 .prig.json 路径存在");

        JsonObject? rigNode;
        try { rigNode = JsonNode.Parse(File.ReadAllText(fullRig)) as JsonObject; }
        catch (JsonException ex) { throw CliError.InvalidParams($".prig.json 解析失败: {ex.Message}"); }

        var joints = new HashSet<string>(StringComparer.Ordinal);
        if (rigNode?["semanticJoints"] is JsonObject sj)
        {
            foreach (var kv in sj)
            {
                joints.Add(kv.Key);
                if (kv.Value != null) joints.Add(kv.Value.ToString());
            }
        }

        var chains = new HashSet<string>(StringComparer.Ordinal);
        if (rigNode?["ikChains"] is JsonArray ic)
        {
            foreach (var item in ic)
            {
                if (item is JsonObject co && co["name"] != null) chains.Add(co["name"]!.ToString());
            }
        }
        return (joints, chains);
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
        if (existing != null && existing.IsIk)
            throw CliError.InvalidParams($"层 '{trimmedName}' 为 ik 层，不能用 anim.layer.add 改写",
                "使用 anim.ik.add / anim.ik.key.add 修改 ik 层");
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

    [CliCommand("anim.ik.add",
        Description = "向 .panim.json 新增或更新一个 IK 目标层（kind=ik）。首次写入会把文档升级为 schemaVersion=2。" +
                      "chain 为 .prig.json 的 ikChains 名（anim.validate 传 rigPath 时校验）；pole 为 \"x,y,z\" 极向量（缺省 0,1,0）。" +
                      "IK 层仅支持 override，不支持骨骼遮罩（作用域由 chain 决定）。目标关键帧用 anim.ik.key.add 添加。" +
                      "同名层若为 fk 层则拒绝（INVALID_PARAMS），不静默改写。weight 单位 [0,1]。",
        Example = """{"path":"Content/Anim/hero.panim.json","name":"hand_ik","chain":"arm_r","weight":1,"pole":"0,1,0"}""")]
    public object AnimIkAdd(string path, string name, string chain, float weight = 1f, string? pole = null)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(chain))
            throw CliError.InvalidParams("path、name、chain 均不能为空");
        if (float.IsNaN(weight) || float.IsInfinity(weight) || weight < 0f || weight > 1f)
            throw CliError.InvalidParams($"weight 必须在 [0,1] 范围内（收到 {weight}）");

        float[]? poleValues = null;
        if (!string.IsNullOrWhiteSpace(pole))
        {
            var parts = pole.Split(',', StringSplitOptions.TrimEntries);
            if (parts.Length != 3
                || !float.TryParse(parts[0], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var px)
                || !float.TryParse(parts[1], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var py)
                || !float.TryParse(parts[2], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var pz)
                || !float.IsFinite(px) || !float.IsFinite(py) || !float.IsFinite(pz))
            {
                throw CliError.InvalidParams($"pole 必须为 \"x,y,z\" 三个有限数（收到 '{pole}'）");
            }
            poleValues = new[] { px, py, pz };
        }

        var project = RequireProject();
        var full = ResolvePath(project, path);
        var doc = LoadOrNewDocument(full);
        var trimmedName = name.Trim();
        var trimmedChain = chain.Trim();

        var existing = doc.Layers.FirstOrDefault(l => l.Name == trimmedName);
        if (existing != null && !existing.IsIk)
            throw CliError.InvalidParams($"层 '{trimmedName}' 已存在且为 fk 层，不能用 anim.ik.add 改写",
                "换一个层名，或先删除该 fk 层");

        var upgraded = doc.SchemaVersion != AnimLayerDocument.IkSchemaVersion;
        doc.SchemaVersion = AnimLayerDocument.IkSchemaVersion;

        if (existing != null)
        {
            existing.Chain = trimmedChain;
            existing.Weight = weight;
            existing.Pole = poleValues;
            existing.Mode = "override";
            existing.Mask = new List<string>();
        }
        else
        {
            doc.Layers.Add(new AnimLayerEntry
            {
                Name = trimmedName,
                ClipIndex = 0,
                Mode = "override",
                Weight = weight,
                Mask = new List<string>(),
                Kind = "ik",
                Chain = trimmedChain,
                Pole = poleValues,
                Target = new List<AnimIkTargetKeyEntry>(),
            });
        }

        File.WriteAllText(full, doc.Serialize());
        var layer = doc.Layers.First(l => l.Name == trimmedName);
        return new
        {
            path = full,
            layer = trimmedName,
            schemaVersion = doc.SchemaVersion,
            schemaUpgraded = upgraded,
            keyCount = layer.Target?.Count ?? 0,
            layerCount = doc.Layers.Count,
        };
    }

    [CliCommand("anim.ik.key.add",
        Description = "向已存在的 ik 层追加或更新一个目标关键帧。time 单位秒（≥0），x/y/z 单位米（骨架根空间），weight ∈ [0,1]。" +
                      "同一 time 的关键帧会被更新；保存时按 time 升序排列。层不存在返回 NOT_FOUND，层为 fk 层返回 INVALID_PARAMS。",
        Example = """{"path":"Content/Anim/hero.panim.json","layer":"hand_ik","time":0.5,"x":0.4,"y":1.2,"z":0.1,"weight":1}""")]
    public object AnimIkKeyAdd(string path, string layer, float time, float x, float y, float z, float weight = 1f)
    {
        if (string.IsNullOrWhiteSpace(path) || string.IsNullOrWhiteSpace(layer))
            throw CliError.InvalidParams("path 和 layer 不能为空");
        if (!float.IsFinite(time) || time < 0f)
            throw CliError.InvalidParams($"time 须为有限非负数（收到 {time}）");
        if (!float.IsFinite(x) || !float.IsFinite(y) || !float.IsFinite(z))
            throw CliError.InvalidParams("x、y、z 须为有限数");
        if (!float.IsFinite(weight) || weight < 0f || weight > 1f)
            throw CliError.InvalidParams($"weight 必须在 [0,1] 范围内（收到 {weight}）");

        var project = RequireProject();
        var full = ResolvePath(project, path);
        var doc = RequireDocument(full, path);
        var trimmedLayer = layer.Trim();
        var target = doc.Layers.FirstOrDefault(l => l.Name == trimmedLayer)
            ?? throw CliError.NotFound($"层 '{trimmedLayer}'", "先用 anim.ik.add 创建 ik 层");
        if (!target.IsIk)
            throw CliError.InvalidParams($"层 '{trimmedLayer}' 不是 ik 层，不能添加目标关键帧", "目标关键帧只属于 kind=ik 层");

        target.Target ??= new List<AnimIkTargetKeyEntry>();
        var key = target.Target.FirstOrDefault(k => k.Time == time);
        if (key != null)
        {
            key.X = x;
            key.Y = y;
            key.Z = z;
            key.Weight = weight;
        }
        else
        {
            target.Target.Add(new AnimIkTargetKeyEntry { Time = time, X = x, Y = y, Z = z, Weight = weight });
        }
        target.Target.Sort((a, b) => a.Time.CompareTo(b.Time));

        File.WriteAllText(full, doc.Serialize());
        return new
        {
            path = full,
            layer = trimmedLayer,
            keyCount = target.Target.Count,
        };
    }

    [CliCommand("anim.crossfade.set",
        Description = "设置 .panim.json 顶层 crossfade（首次写入升级为 schemaVersion=2）。基础姿态 = 混合(base@t, clips[to]@(toTime+t), alpha)；" +
                      "to 为 clip 序号（≥0），toTime 单位秒（≥0，缺省 0），alpha 为常量 ∈ [0,1]（0=全 base，1=全 to）。烘焙导出时生效。",
        Example = """{"path":"Content/Anim/hero.panim.json","to":1,"toTime":0,"alpha":0.5}""")]
    public object AnimCrossfadeSet(string path, int to, float alpha, float toTime = 0f)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空");
        if (to < 0)
            throw CliError.InvalidParams($"to 不能为负数（收到 {to}）");
        if (!float.IsFinite(toTime) || toTime < 0f)
            throw CliError.InvalidParams($"toTime 须为有限非负数（收到 {toTime}）");
        if (!float.IsFinite(alpha) || alpha < 0f || alpha > 1f)
            throw CliError.InvalidParams($"alpha 必须在 [0,1] 范围内（收到 {alpha}）");

        var project = RequireProject();
        var full = ResolvePath(project, path);
        var doc = LoadOrNewDocument(full);
        var upgraded = doc.SchemaVersion != AnimLayerDocument.IkSchemaVersion;
        doc.SchemaVersion = AnimLayerDocument.IkSchemaVersion;
        doc.Crossfade = new AnimCrossfadeEntry { To = to, ToTime = toTime, Alpha = alpha };

        File.WriteAllText(full, doc.Serialize());
        return new
        {
            path = full,
            schemaVersion = doc.SchemaVersion,
            schemaUpgraded = upgraded,
            to,
            toTime,
            alpha,
        };
    }

    [CliCommand("anim.crossfade.clear",
        Description = "移除 .panim.json 顶层 crossfade，基础姿态恢复为纯 base clip（幂等：本就没有时也返回 ok）。",
        Example = """{"path":"Content/Anim/hero.panim.json"}""")]
    public object AnimCrossfadeClear(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空");
        var project = RequireProject();
        var full = ResolvePath(project, path);
        var doc = RequireDocument(full, path);
        var hadCrossfade = doc.Crossfade != null;
        doc.Crossfade = null;

        File.WriteAllText(full, doc.Serialize());
        return new
        {
            path = full,
            cleared = hadCrossfade,
        };
    }

    [CliCommand("anim.validate",
        Description = "对 .panim.json 执行确定性约束自检：schema（1|2）、layer mode/weight/重复名/事件时间、" +
                      "ik 层结构（chain/pole/space/target 时间严格递增与权重范围）、fk 层不得携带 ik 字段、crossfade 范围。" +
                      "传入 rigPath 时额外校验 fk mask 关节是否在 RigProfile 已知关节/别名集中，以及 ik chain 名是否存在。返回 ok 与结构化 issues。" +
                      "另传 skeletonPath + animsPath 时执行运动学自检（与 anim.export_gltf 同输入烘焙后逐帧检查）：" +
                      "穿地（关节世界 y < groundY，单位 m，预设 -0.005）；hinge 限位超限（需 rigPath，单位度，容差 limitToleranceDeg 预设 0.01）；" +
                      "角速度超限（相邻帧角速度 > maxAngularSpeedDegPerSec，单位 度/秒，预设 720，抽搐判据）。" +
                      "fps 单位 Hz，范围 (0,240]；clipIndex 为 .anims 中的 clip 下标。含 ik 层时运动学自检必须提供 rigPath。" +
                      "返回 kinematic.counts 与 kinematic.violations（kind/frame/time/joint/jointName/value/limit），kinematic.thresholds 回显实际阈值；ok = 结构校验通过 且 运动学无违例。" +
                      "阈值为预设，按项目用参数覆盖。只传 skeletonPath 或 animsPath 之一 → INVALID_PARAMS。原生引擎未加载时运动学部分返回 NOT_READY。",
        Example = """{"path":"Content/Anim/hero.panim.json","rigPath":"Content/Rigs/hero.prig.json","skeletonPath":"Content/Cooked/hero.skel","animsPath":"Content/Cooked/hero.anims","clipIndex":0,"fps":30,"groundY":-0.005,"limitToleranceDeg":0.01,"maxAngularSpeedDegPerSec":720}""")]
    public object AnimValidate(string path, string? rigPath = null, string? skeletonPath = null, string? animsPath = null,
        int clipIndex = 0, float fps = 30f, float groundY = -0.005f, float limitToleranceDeg = 0.01f,
        float maxAngularSpeedDegPerSec = 720f)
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
                issues = new[] { ToCliIssue(new AnimValidationIssue("anim.parse", "error", "root", err ?? "parse failed")) },
            };
        }

        HashSet<string>? knownJoints = null;
        HashSet<string>? knownChains = null;
        if (!string.IsNullOrWhiteSpace(rigPath))
        {
            (knownJoints, knownChains) = LoadRigIndex(project, rigPath!);
        }

        var issues = AnimValidator.Validate(doc, knownJoints, knownChains);
        var issueList = issues.Select(ToCliIssue).ToArray();

        // 未请求运动学：保持原有返回形状不变。
        if (string.IsNullOrWhiteSpace(skeletonPath) && string.IsNullOrWhiteSpace(animsPath))
        {
            return new
            {
                ok = issues.Count == 0,
                path = full,
                issueCount = issues.Count,
                issues = issueList,
            };
        }

        var (kinematicOk, kinematic) = RunKinematicValidation(project, doc, full, skeletonPath, animsPath, rigPath,
            clipIndex, fps, groundY, limitToleranceDeg, maxAngularSpeedDegPerSec);
        return new
        {
            ok = issues.Count == 0 && kinematicOk,
            path = full,
            issueCount = issues.Count,
            issues = issueList,
            kinematic,
        };
    }

    private static (bool Ok, JsonNode? Report) RunKinematicValidation(Project project, AnimLayerDocument doc, string fullLayers,
        string? skeletonPath, string? animsPath, string? rigPath, int clipIndex, float fps, float groundY,
        float limitToleranceDeg, float maxAngularSpeedDegPerSec)
    {
        if (string.IsNullOrWhiteSpace(skeletonPath) || string.IsNullOrWhiteSpace(animsPath))
            throw CliError.InvalidParams("运动学自检需同时提供 skeletonPath 与 animsPath");
        if (clipIndex < 0)
            throw CliError.InvalidParams("clipIndex 不能为负数");
        if (float.IsNaN(fps) || float.IsInfinity(fps) || fps <= 0f || fps > 240f)
            throw CliError.InvalidParams($"fps 必须在 (0, 240] 内（收到 {fps}）");
        if (float.IsNaN(groundY) || float.IsInfinity(groundY))
            throw CliError.InvalidParams($"groundY 必须为有限值（收到 {groundY}）");
        if (float.IsNaN(limitToleranceDeg) || float.IsInfinity(limitToleranceDeg) || limitToleranceDeg < 0f)
            throw CliError.InvalidParams($"limitToleranceDeg 必须为 ≥ 0 的有限值（收到 {limitToleranceDeg}）");
        if (float.IsNaN(maxAngularSpeedDegPerSec) || float.IsInfinity(maxAngularSpeedDegPerSec) || maxAngularSpeedDegPerSec <= 0f)
            throw CliError.InvalidParams($"maxAngularSpeedDegPerSec 必须为 > 0 的有限值（收到 {maxAngularSpeedDegPerSec}）");

        var fullSkeleton = ResolvePath(project, skeletonPath!);
        var fullAnims = ResolvePath(project, animsPath!);
        if (!File.Exists(fullSkeleton))
            throw CliError.NotFound($"骨架文件 '{skeletonPath}'", "先通过 ContentTools 导入生成 cooked .skel（PRIMALSKEL1）");
        if (!File.Exists(fullAnims))
            throw CliError.NotFound($"动画容器 '{animsPath}'", "先通过 ContentTools 导入生成 cooked .anims（PNS1）");

        string? fullRig = null;
        if (!string.IsNullOrWhiteSpace(rigPath))
        {
            fullRig = ResolvePath(project, rigPath!);
            if (!File.Exists(fullRig))
                throw CliError.NotFound($"RigProfile '{rigPath}'", "确认 .prig.json 路径存在");
        }
        if (doc.Layers.Any(l => l.IsIk) && fullRig == null)
            throw CliError.InvalidParams("分层文件含 ik 层，运动学自检必须提供 rigPath（RigProfile）",
                "传入 rigPath 指向 .prig.json，其 ikChains 须包含各 ik 层的 chain");

        if (!AnimGltfNative.Available)
            throw CliError.NotReady("原生引擎未加载（EngineDLL 不可用），无法执行运动学自检",
                "在编辑器运行中调用；结构校验仍可通过不传 skeletonPath/animsPath 单独执行");

        var ok = AnimGltfNative.ValidateBakedKinematics(fullSkeleton, fullAnims, (uint)clipIndex, fullLayers, fullRig,
            fps, groundY, limitToleranceDeg, maxAngularSpeedDegPerSec, out var reportJson);
        var report = ParseReport(reportJson);
        if (report == null)
            throw new CliError(CliErrorCodes.EngineError, "运动学自检报告无法解析", "原生返回了非 JSON 报告，请检查 EngineDLL 版本");
        // report.error.code = 0 表示无引擎错误；ok=false 且 code=0 仅代表存在违例（正常返回）。
        var errorCode = report["error"]?["code"]?.GetValue<uint>() ?? 0u;
        if (errorCode != 0u)
        {
            var message = report["error"]?["message"]?.ToString() ?? "未知错误";
            // 1 = 输入非法、2 = JSON/结构解析失败：调用方问题；其余（如 bake 失败）属引擎侧错误。
            if (errorCode == 1u || errorCode == 2u)
                throw CliError.InvalidParams($"运动学自检输入无效: {message}", "检查骨架、动画容器、rigPath 与阈值是否与烘焙输入一致");
            throw new CliError(CliErrorCodes.EngineError, $"运动学自检失败: {message}", "查看原生报告 error 字段");
        }
        return (ok, report);
    }

    // CLI 协议字段统一 camelCase（框架对 record 不做命名转换，此处显式投影）。
    private static object ToCliIssue(AnimValidationIssue i) => new
    {
        code = i.Code,
        severity = i.Severity,
        target = i.Target,
        message = i.Message,
    };

    [CliCommand("anim.export_gltf",
        Description = "把 cooked 骨架（.skel）与动画容器（.anims）中第 clipIndex 个 clip 烘焙为标准 glTF 2.0（单文件，缓冲内嵌），供动画师精修。" +
                      "逐帧烘焙：base clip（layersPath 中 schemaVersion=2 的顶层 crossfade 生效）→ 分层（fk 层 override/additive，" +
                      "ik 层按 rigPath 的 ikChains 求解后写入）→ 逐帧 TRS。含 ik 层时必须提供 rigPath。" +
                      "layersPath 先经本地 error 级校验（传 rigPath 时同时校验 ik chain 名）。导出前内存自检：重导入姿态误差需 ≤ 1e-4，失败则不写盘。" +
                      "fps 单位 Hz，范围 (0,240]。原生引擎未加载时返回 NOT_READY。",
        Example = """{"skeletonPath":"Content/Cooked/hero.skel","animsPath":"Content/Cooked/hero.anims","clipIndex":0,"layersPath":"Content/Anim/hero.panim.json","rigPath":"Content/Rigs/hero.prig.json","fps":30,"outPath":"Export/hero_baked.gltf"}""")]
    public object AnimExportGltf(string skeletonPath, string animsPath, string outPath,
        int clipIndex = 0, string? layersPath = null, string? rigPath = null, float fps = 30f)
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

        HashSet<string>? rigChains = null;
        string? fullRig = null;
        if (!string.IsNullOrWhiteSpace(rigPath))
        {
            fullRig = ResolvePath(project, rigPath!);
            rigChains = LoadRigIndex(project, rigPath!).Chains;
        }

        string? fullLayers = null;
        if (!string.IsNullOrWhiteSpace(layersPath))
        {
            fullLayers = ResolvePath(project, layersPath!);
            if (!File.Exists(fullLayers))
                throw CliError.NotFound($"AnimLayerDoc '{layersPath}'", "确认 .panim.json 路径存在");
            var (doc, err) = AnimLayerDocument.Load(File.ReadAllText(fullLayers));
            if (doc == null) throw CliError.InvalidParams($".panim.json 加载失败: {err}");
            var blocking = AnimValidator.Validate(doc, null, rigChains).FirstOrDefault(i => i.Severity == "error");
            if (blocking != null)
                throw CliError.InvalidParams($"分层文件未通过校验: {blocking.Message}（{blocking.Code}）",
                    "先运行 anim.validate 修复全部 error 级问题后再导出");
            if (doc.Layers.Any(l => l.IsIk) && fullRig == null)
                throw CliError.InvalidParams("分层文件含 ik 层，必须提供 rigPath（RigProfile）",
                    "传入 rigPath 指向 .prig.json，其 ikChains 须包含各 ik 层的 chain");
        }

        if (!AnimGltfNative.Available)
            throw CliError.NotReady("原生引擎未加载（EngineDLL 不可用），无法烘焙导出",
                "在编辑器运行中调用；离线场景可使用 primal-engine 通道");

        var dir = Path.GetDirectoryName(fullOut);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        var ok = AnimGltfNative.ExportBakedGltf(fullSkeleton, fullAnims, (uint)clipIndex, fullLayers, fullRig, fps, fullOut,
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

    [CliCommand("anim.reimport.repair",
        Description = "重导入失配修复（写入改名映射，图层保持不变）：把 anim.reimport.check 的 missingJoints（骨架有、文件无的骨骼）映射到 extraNodes 中的 glTF 节点，" +
                      "结果写入 .panim.json 的 jointRenames 字段。renamesJson 为 JSON 对象字符串 { \"骨骼名\": \"glTF 节点名\" }，名称区分大小写；" +
                      "骨骼必须在 missingJoints 中、节点必须在 extraNodes 中且同一节点只能被一个骨骼占用，否则 INVALID_PARAMS 且不写盘。" +
                      "写盘后再次对账，返回 before / after 两份报告与 ok（ok = 修复后整体通过重导入对账）。图层、遮罩、事件、crossfade 不被改写。" +
                      "原生引擎未加载时返回 NOT_READY。",
        Example = """{"skeletonPath":"Content/Cooked/hero.skel","gltfPath":"Export/hero_edited.gltf","layersPath":"Content/Anim/hero.panim.json","renamesJson":"{\"upper_arm\":\"UpperArm_R\"}"}""")]
    public object AnimReimportRepair(string skeletonPath, string gltfPath, string layersPath, string renamesJson)
    {
        if (string.IsNullOrWhiteSpace(skeletonPath) || string.IsNullOrWhiteSpace(gltfPath) || string.IsNullOrWhiteSpace(layersPath))
            throw CliError.InvalidParams("skeletonPath、gltfPath、layersPath 不能为空");
        var requested = ParseRenames(renamesJson);

        var project = RequireProject();
        var fullSkeleton = ResolvePath(project, skeletonPath);
        var fullGltf = ResolvePath(project, gltfPath);
        var fullLayers = ResolvePath(project, layersPath);
        if (!File.Exists(fullSkeleton))
            throw CliError.NotFound($"骨架文件 '{skeletonPath}'", "先通过 ContentTools 导入生成 cooked .skel（PRIMALSKEL1）");
        if (!File.Exists(fullGltf))
            throw CliError.NotFound($"glTF 文件 '{gltfPath}'", "确认 .gltf 路径存在");
        if (!File.Exists(fullLayers))
            throw CliError.NotFound($"AnimLayerDoc '{layersPath}'", "确认 .panim.json 路径存在");

        if (!AnimGltfNative.Available)
            throw CliError.NotReady("原生引擎未加载（EngineDLL 不可用），无法执行重导入修复",
                "在编辑器运行中调用；修复前对账可先用 anim.reimport.check");

        var (_, beforeReport) = RunReimportCheck(fullSkeleton, fullLayers, fullGltf);
        var (doc, loadErr) = AnimLayerDocument.Load(File.ReadAllText(fullLayers));
        if (doc == null)
            throw CliError.InvalidParams($".panim.json 加载失败: {loadErr}", "先修复分层文件的结构错误再修复重导入");
        var planError = AnimReimportRepairPlanner.ValidateRequest(beforeReport, requested, doc.JointRenames);
        if (planError != null)
            throw CliError.InvalidParams($"重导入修复请求无效: {planError}",
                "先运行 anim.reimport.check，从 missingJoints / extraNodes 中选择匹配项");
        AnimReimportRepairPlanner.Apply(doc, requested);

        // 先写临时文件再原子替换，避免中途失败留下半写入的分层文件。
        var tmp = fullLayers + ".repair.tmp";
        File.WriteAllText(tmp, doc.Serialize());
        File.Move(tmp, fullLayers, overwrite: true);

        var (afterOk, afterReport) = RunReimportCheck(fullSkeleton, fullLayers, fullGltf);
        return new
        {
            path = fullLayers,
            ok = afterOk,
            applied = requested.Select(kv => new { joint = kv.Key, node = kv.Value }).ToArray(),
            before = beforeReport,
            after = afterReport,
        };
    }

    private static Dictionary<string, string> ParseRenames(string renamesJson)
    {
        JsonNode? root;
        try { root = JsonNode.Parse(renamesJson); }
        catch (JsonException) { throw CliError.InvalidParams("renamesJson 不是合法 JSON"); }
        if (root is not JsonObject obj)
            throw CliError.InvalidParams("renamesJson 必须是 JSON 对象 { \"骨骼名\": \"glTF 节点名\" }");
        var map = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var kv in obj)
        {
            if (string.IsNullOrWhiteSpace(kv.Key))
                throw CliError.InvalidParams("renamesJson 的骨骼名不能为空");
            var node = kv.Value is JsonValue v && v.TryGetValue<string>(out var str) ? str : null;
            if (string.IsNullOrWhiteSpace(node))
                throw CliError.InvalidParams($"renamesJson['{kv.Key}'] 必须是非空的 glTF 节点名字符串");
            map[kv.Key] = node;
        }
        if (map.Count == 0)
            throw CliError.InvalidParams("renamesJson 不能为空对象");
        return map;
    }

    private static (bool Ok, JsonNode? Report) RunReimportCheck(string skeletonPath, string layersPath, string gltfPath)
    {
        var ok = AnimGltfNative.ReimportCheck(skeletonPath, layersPath, gltfPath, out var reportJson);
        var report = ParseReport(reportJson);
        if (report == null)
            throw new CliError(CliErrorCodes.EngineError, "重导入对账报告无法解析", "原生返回了非 JSON 报告，请检查 EngineDLL 版本");
        // 报告顶层 code：0 = 无引擎错误；1 输入非法 / 2 解析失败 属调用方输入问题。
        var errorCode = report["code"]?.GetValue<uint>() ?? 0u;
        if (errorCode == 1u || errorCode == 2u)
            throw CliError.InvalidParams($"重导入对账输入无效: {report["message"]?.ToString()}",
                "检查 skeletonPath / gltfPath / layersPath 指向的文件是否为有效的 cooked 骨架、glTF 与 .panim.json");
        if (errorCode != 0u)
            throw new CliError(CliErrorCodes.EngineError, $"重导入对账失败: {report["message"]?.ToString()}", "查看原生报告 code 字段");
        return (ok, report);
    }

    private static JsonNode? ParseReport(string reportJson)
    {
        try { return JsonNode.Parse(reportJson); }
        catch (JsonException) { return null; }
    }
}
