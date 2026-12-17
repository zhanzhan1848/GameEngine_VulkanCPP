using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Threading;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Editors.Geometry;
using PrimalEditor_Avalonia.Editors.Texture;
using PrimalEditor_Avalonia.Import;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Native.Importers;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// aiasset 域命令面（AI 资产导入闭环，2026-11 落地 / 2026-12 扩展骨骼生成）：
/// 把生成式 3D 资产接进引擎资产管线。骨骼化资产走 AssetImporter 的
/// CookCharacter-first 路径（.mesh/.skel/.anims 五件套），静态资产走
/// MeshImporterPlugin 全链（cook → 纹理 TEXR → 默认材质 → AssetRegistry），
/// 全程复用编辑器导入路径，不造第二事实源。
///
/// 五个 verb：
///  - aiasset.import        本地 GLB/FBX/OBJ 直导（Scaniverse 采集件 / rigged GLB 入口）
///  - aiasset.generate      提交 Meshy 生成任务（文生 / 单图 / 多视图 1-4 图 → 3D）
///  - aiasset.rig           对生成任务或本地 GLB 追加 auto-rig（人形骨架 + 蒙皮 + 基础动画）
///  - aiasset.fetch         附着已在网页端生成的远端任务，拉回本地导入
///  - aiasset.cook-texture  源贴图 → 引擎 .texture（PBR 贴图进材质链的手动入口）
///
/// 长任务模式与 scene.bake_lightmaps 相同：命令立即返回 taskId，HTTP
/// 轮询/下载/导入在后台线程跑（避开 CLI 客户端 30s 读超时），进度经
/// task.status 的 progress/progressLabel 查看。
/// </summary>
public class AiAssetCommands
{
    // 生成族（text/image/multi-image-to-3d）走 v2：轮询统一经 /tasks/{id}，
    // 结果在 output.model_urls（兼容根级 model_urls 的旧形态）。
    private const string MeshyBaseUrl = "https://api.meshy.ai/openapi/v2";
    // rigging 官方文档当前仍为 v1 形态（/openapi/v1/rigging，v2 端点未经实测
    // 确认）；v1 于 2027-03-15 退役，迁移时只需改本常量与轮询解析。
    private const string MeshyRigBaseUrl = "https://api.meshy.ai/openapi/v1";

    private static readonly string[] ImageExtensions = { ".jpg", ".jpeg", ".png", ".webp" };
    private const long MaxImageDataBytes = 20L << 20;   // Meshy image_to_3d 单图上限
    private const long MaxRigModelBytes = 100L << 20;   // Meshy rigging model_url data URI 上限

    private static HttpClient? _http;
    private static HttpClient Http => _http ??= new HttpClient
    {
        // 总超时由命令的 timeout_seconds 经 CancellationToken 控制；
        // HttpClient 实例级超时关闭，避免下载大模型被全局超时掐断。
        Timeout = Timeout.InfiniteTimeSpan,
    };

    private static Project RequireProject()
    {
        var worldEditor = EditorServices.WorldEditor
            ?? throw CliError.NotReady("当前没有打开的项目", "先在编辑器中打开项目（或 PRIMAL_OPEN_PROJECT）");
        return worldEditor.Project
            ?? throw CliError.NotReady("当前项目未加载", "先在编辑器中打开项目");
    }

    private static string RequireProviderKey(string provider)
    {
        if (provider != "meshy")
        {
            // Tripo v2 openapi 端点已于 2026-10-31 关停（官方 SDK 文档记载），
            // 适配器接口预留，待对齐其现行 API（v3，P2/v3.0-rig）后再接线。
            throw CliError.InvalidParams(
                $"provider '{provider}' 暂不可用：当前仅支持 meshy",
                "tripo 适配待其现行 API 核验后接入（v2 openapi 已于 2026-10-31 关停）");
        }
        var key = Environment.GetEnvironmentVariable("MESHY_API_KEY");
        if (string.IsNullOrWhiteSpace(key))
        {
            // 项目根 .env 兜底：编辑器进程 env 来自启动它的 shell，换终端/IDE
            // 启动会丢；key 随项目走（MESHY_API_KEY=... 一行，projects_test/
            // 整目录已 gitignore）。进程环境变量优先（标准覆盖语义）。
            var projectRoot = EditorServices.WorldEditor?.Project?.Path;
            if (!string.IsNullOrEmpty(projectRoot) &&
                ProjectEnvFile.TryRead(projectRoot, "MESHY_API_KEY", out var fromFile) &&
                !string.IsNullOrWhiteSpace(fromFile))
                key = fromFile;
        }
        if (string.IsNullOrWhiteSpace(key))
            throw CliError.NotReady("缺少 Meshy API key",
                "设置 MESHY_API_KEY（环境变量，或项目根 .env 一行 MESHY_API_KEY=你的key）后重开项目");
        return key;
    }

    // ------------------------------------------------------------------ //
    // verbs                                                               //
    // ------------------------------------------------------------------ //

    [CliCommand("aiasset.import",
        Description = "把本地模型文件（.glb/.gltf/.fbx/.obj——Scaniverse/Polycam 采集重建件、" +
                      "Meshy 等生成式工具导出件）按 AI 资产预设导入当前项目。导入策略：" +
                      "先 CookCharacter 骨骼化（glb/gltf/fbx；成功产出 .mesh/.skel/.anims/" +
                      ".skel.report.json 五件套 + 纹理 TEXR + 默认材质图 pin4/5/6），失败回退" +
                      "静态 cook 全链。产物落 Content/AiAssets/&lt;name&gt;/。后台长任务，返回 " +
                      "taskId，task.status 查进度，task.list 的 artifacts 看产物清单。" +
                      "前置：已打开项目、引擎已加载。失败语义：任务 failed，task.status 的 " +
                      "error 给出原因（文件不存在/引擎未加载/cook 失败/60s 导入超时）。",
        Example = """{"path":"/tmp/robot_rigged.glb","name":"robot_v1"}""")]
    public object ImportFile(string path, string? name = null)
    {
        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
            throw CliError.NotFound($"模型文件不存在: {path}", "检查 path 参数（支持 .glb/.gltf/.fbx/.obj）");
        RequireProject();
        if (!NativeEngineBridge.IsLoaded)
            throw CliError.NotReady("引擎未加载", "本命令需要引擎在线（编辑器正常启动即满足）");

        var stem = SanitizeName(string.IsNullOrWhiteSpace(name)
            ? Path.GetFileNameWithoutExtension(path) : name!);
        var destination = Path.Combine(RequireProject().ContentPath, "AiAssets", stem);
        var (task, cts) = SubmitBackground("aiasset-import", $"AI asset import: {Path.GetFileName(path)}");
        RunBackground(task, cts, async ct =>
        {
            await ImportModelFileAsync(path, stem, task, ct);
            return destination;
        });
        return new
        {
            task = task.Id,
            kind = task.Kind,
            source = path,
            destination,
            note = "后台导入中；task.status 查进度，asset.list 查注册结果",
        };
    }

    [CliCommand("aiasset.generate",
        Description = "提交 Meshy 3D 生成任务（三选一：prompt=文生；image=单图 URL；" +
                      "image_paths=本地多视图 1-4 张 jpg/png/webp，每张 ≤20MB，第一张为正视图，" +
                      "经 base64 data URI 上传）。多视图/图生对 Meshy v2 端点（multi-image-to-3d/" +
                      "image-to-3d），pbr=true → texture_model=meshy-7 + enable_pbr（金属/粗糙度/" +
                      "法线贴图，引擎 ORM 链消费），pbr=false → meshy-n1（仅 base color）。" +
                      "ai_model 缺省 latest（=meshy-7.5）；geometry_resolution 仅多视图端点收" +
                      "（standard/2k/4k，默认 2k，4k 需 meshy-7.5/latest）；texture_resolution " +
                      "2k/4k/8k（默认 2k）。art_style 仅文生模式透传（缺省不发）。" +
                      "完成后下载 GLB 并自动走 aiasset.import 的导入链（骨骼化 GLB 自动产 " +
                      ".skel/.anims）。timeout_seconds 总超时（默认 900s，生成通常 1-5 分钟，" +
                      "多视图/PBR 偏上限）。后台长任务，返回 taskId + remoteTask（Meshy 任务 id，" +
                      "可先用网页端看预览）。前置：MESHY_API_KEY（环境变量，或项目根 .env " +
                      "一行 MESHY_API_KEY=你的key——环境变量优先）+ 已打开项目。" +
                      "失败语义：任务 failed（key 缺失为命令级 NOT_READY；远端 FAILED/超时/" +
                      "下载失败/导入失败在 task.status 的 error 中给出）。",
        Example = """{"provider":"meshy","image_paths":["/tmp/views/front.png","/tmp/views/side.png","/tmp/views/back.png"],"pbr":true}""")]
    public object Generate(string provider = "meshy", string? prompt = null, string? image = null,
        string[]? image_paths = null, string? ai_model = null, string? art_style = null,
        string geometry_resolution = "2k", string texture_resolution = "2k", bool pbr = true,
        uint timeout_seconds = 900)
    {
        var apiKey = RequireProviderKey(provider);
        RequireProject();

        var hasPaths = image_paths is { Length: > 0 };
        if (!hasPaths && string.IsNullOrWhiteSpace(prompt) && string.IsNullOrWhiteSpace(image))
            throw CliError.InvalidParams(
                "prompt / image / image_paths 至少给一个",
                "prompt=文生 3D；image=单图 URL；image_paths=本地多视图 1-4 张（推荐：正/侧/背 A-pose 三视图）");

        // 模式优先级：image_paths > image > prompt（三选一，显式互斥报错更友好）。
        if (hasPaths && (!string.IsNullOrWhiteSpace(image) || !string.IsNullOrWhiteSpace(prompt)))
            throw CliError.InvalidParams(
                "image_paths 与 prompt/image 互斥",
                "多视图走 multi-image-to-3d；要改用单图/文生请去掉 image_paths");
        var mode = hasPaths ? "multi" : (!string.IsNullOrWhiteSpace(image) ? "image" : "prompt");
        if (mode == "image" && !image!.StartsWith("http://", StringComparison.OrdinalIgnoreCase) &&
            !image.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
            throw CliError.InvalidParams("image 仅支持 http(s) URL", "本地图片请改用 image_paths（自动 base64 上传）");
        if (hasPaths && (image_paths!.Length > 4))
            throw CliError.InvalidParams($"image_paths 最多 4 张，收到 {image_paths.Length}",
                "Meshy multi-image-to-3d 上限 4 张；推荐正/侧/背三视图");
        var dataUris = hasPaths ? ValidateImages(image_paths!) : null;

        var endpoint = mode switch
        {
            "multi" => "multi-image-to-3d",
            "image" => "image-to-3d",
            _ => "text-to-3d",
        };
        var (task, cts) = SubmitBackground("aiasset-generate",
            $"Meshy {endpoint}: {(mode == "multi" ? $"{image_paths!.Length} views" : mode == "image" ? image : prompt)}");
        RunBackground(task, cts, async ct =>
        {
            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(TimeSpan.FromSeconds(Math.Max(60, timeout_seconds)));

            var body = BuildGenerationBody(mode, prompt, image, dataUris,
                ai_model, art_style, geometry_resolution, texture_resolution, pbr);
            var remoteId = await MeshySubmitAsync(apiKey, $"{MeshyBaseUrl}/{endpoint}", body, timeoutCts.Token);
            TaskRegistry.ReportProgress(task, 0.05, $"meshy submitted: {remoteId}");
            var glbUrl = await MeshyPollGenerationAsync(apiKey, remoteId, task, timeoutCts.Token);
            var local = await DownloadAsync(glbUrl, "meshy_" + remoteId, task, timeoutCts.Token);
            return await ImportModelFileAsync(local, "meshy_" + ShortId(remoteId), task, timeoutCts.Token);
        });
        return new
        {
            task = task.Id,
            kind = task.Kind,
            provider,
            mode,
            prompt = mode == "prompt" ? prompt : null,
            image = mode == "image" ? image : null,
            imageCount = hasPaths ? image_paths!.Length : 0,
            pbr,
            note = "后台生成+下载+导入中；task.status 查进度。生成通常 1-5 分钟",
        };
    }

    [CliCommand("aiasset.rig",
        Description = "对 Meshy 生成任务或本地 GLB 追加 auto-rig（人形/四足骨架 + 蒙皮权重 + " +
                      "基础 walk/run 动画）。二选一：remote_task=aiasset.generate 返回的 " +
                      "remoteTask（input_task_id 直引用，免下载上传）；path=本地 GLB（≤100MB，" +
                      "base64 data URI 上传，角色须朝 +Z）。animation_type biped|quadruped" +
                      "（默认 biped）；skeleton_template 默认 meshyrig，可选 mixamo/ue5_mannequin/" +
                      "unity_humanoid/blender_rigify_basic_human 等（biped 限定）；height_meters " +
                      "目标身高（米，默认 1.8）；include_fingers 默认 false（测试模型无需手指骨）。" +
                      "完成后下载 rigged GLB 走 aiasset.import 导入链（产出 .skel/.anims）；" +
                      "animations=true 时同时下载 Meshy 附赠的 walk/run 动画 GLB 落 task " +
                      "artifacts（anim-walk/anim-run，仅存档不导入——供 S2/S3 序列重定向取用）。" +
                      "上限 38 万三角面（超出先 remesh）。timeout_seconds 总超时（默认 1200s，" +
                      "rig+动画通常 1-3 分钟）。前置：MESHY_API_KEY（环境变量或项目根 .env，" +
                      "环境变量优先）+ 已打开项目。失败语义同 " +
                      "aiasset.generate。",
        Example = """{"provider":"meshy","remote_task":"cb1f1c22-...","skeleton_template":"meshyrig","height_meters":1.8}""")]
    public object Rig(string provider = "meshy", string? remote_task = null, string? path = null,
        string animation_type = "biped", string skeleton_template = "meshyrig",
        double height_meters = 1.8, bool include_fingers = false, bool animations = true,
        uint timeout_seconds = 1200)
    {
        var apiKey = RequireProviderKey(provider);
        RequireProject();

        var hasTask = !string.IsNullOrWhiteSpace(remote_task);
        var hasPath = !string.IsNullOrWhiteSpace(path);
        if (hasTask == hasPath)
            throw CliError.InvalidParams(
                "remote_task 与 path 必须二选一",
                "remote_task=引用 aiasset.generate 的 remoteTask（推荐）；path=本地 rigged-ready GLB");
        if (animation_type is not ("biped" or "quadruped"))
            throw CliError.InvalidParams($"animation_type 仅支持 biped|quadruped，收到 '{animation_type}'",
                "人形机器人用 biped；skeleton_template 仅 biped 生效");

        var (task, cts) = SubmitBackground("aiasset-rig",
            $"Meshy rig: {(hasTask ? $"task {ShortId(remote_task!)}" : Path.GetFileName(path))}");
        RunBackground(task, cts, async ct =>
        {
            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(TimeSpan.FromSeconds(Math.Max(60, timeout_seconds)));

            string? modelDataUri = null;
            if (hasPath) modelDataUri = await DataUriAsync(path!, MaxRigModelBytes, "rigging model", timeoutCts.Token);
            var body = new Dictionary<string, object?>
            {
                ["input_task_id"] = hasTask ? remote_task : null,
                ["model_url"] = modelDataUri,
                ["animation_type"] = animation_type,
                ["height_meters"] = height_meters,
                ["skeleton_template"] = animation_type == "biped" ? skeleton_template : null,
                ["include_fingers"] = include_fingers,
            };
            var rigId = await MeshySubmitAsync(apiKey, $"{MeshyRigBaseUrl}/rigging", body, timeoutCts.Token);
            TaskRegistry.ReportProgress(task, 0.05, $"meshy rig submitted: {rigId}");
            var (riggedUrl, walkUrl, runUrl) =
                await MeshyPollRigAsync(apiKey, rigId, task, timeoutCts.Token);

            var local = await DownloadAsync(riggedUrl, "meshy_rig_" + rigId, task, timeoutCts.Token);
            var sidecar = await ImportModelFileAsync(local, "meshy_rig_" + ShortId(rigId), task, timeoutCts.Token);

            if (animations)
            {
                if (!string.IsNullOrEmpty(walkUrl))
                    await StashAnimationAsync(walkUrl, "meshy_rig_walk_" + ShortId(rigId), task, timeoutCts.Token);
                if (!string.IsNullOrEmpty(runUrl))
                    await StashAnimationAsync(runUrl, "meshy_rig_run_" + ShortId(rigId), task, timeoutCts.Token);
            }
            return sidecar;
        });
        return new
        {
            task = task.Id,
            kind = task.Kind,
            provider,
            remote_task = hasTask ? remote_task : null,
            path = hasPath ? path : null,
            animation_type,
            skeleton_template = animation_type == "biped" ? skeleton_template : null,
            animations,
            note = "后台 rig+下载+导入中；task.status 查进度，artifacts 看 .skel/.anims 与 walk/run GLB",
        };
    }

    [CliCommand("aiasset.fetch",
        Description = "附着已在 Meshy 网页端生成的远端任务：轮询至完成后下载 GLB 并走 " +
                      "aiasset.import 的导入链。kind=text|image|multi|rig 指明任务族" +
                      "（默认 text；multi/rig 分别对应多视图生成与 rigging 任务，其轮询端点与" +
                      "结果字段不同）。timeout_seconds 总超时（默认 900s；注意 Meshy 的 " +
                      "model_urls 约 1 小时过期，尽快拉回）。后台长任务，返回 taskId。" +
                      "前置：MESHY_API_KEY（环境变量或项目根 .env，环境变量优先）+ 已打开项目。" +
                      "失败语义同 aiasset.generate。",
        Example = """{"provider":"meshy","remote_task":"cb1f1c22-...","kind":"multi"}""")]
    public object Fetch(string remote_task, string provider = "meshy", string kind = "text",
        uint timeout_seconds = 900)
    {
        var apiKey = RequireProviderKey(provider);
        RequireProject();
        if (string.IsNullOrWhiteSpace(remote_task))
            throw CliError.InvalidParams("remote_task 不能为空", "填 Meshy 任务 id（网页端任务详情可见）");
        if (kind is not ("text" or "image" or "multi" or "rig"))
            throw CliError.InvalidParams($"kind 仅支持 text|image|multi|rig，收到 '{kind}'",
                "text/image/multi=生成族任务；rig=auto-rig 任务");

        var (task, cts) = SubmitBackground("aiasset-fetch", $"Meshy fetch {kind}/{remote_task}");
        RunBackground(task, cts, async ct =>
        {
            using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeoutCts.CancelAfter(TimeSpan.FromSeconds(Math.Max(60, timeout_seconds)));

            if (kind == "rig")
            {
                var (riggedUrl, _, _) = await MeshyPollRigAsync(apiKey, remote_task, task, timeoutCts.Token);
                var rigLocal = await DownloadAsync(riggedUrl, "meshy_rig_" + remote_task, task, timeoutCts.Token);
                return await ImportModelFileAsync(rigLocal, "meshy_rig_" + ShortId(remote_task), task, timeoutCts.Token);
            }
            var glbUrl = await MeshyPollGenerationAsync(apiKey, remote_task, task, timeoutCts.Token);
            var local = await DownloadAsync(glbUrl, "meshy_" + remote_task, task, timeoutCts.Token);
            return await ImportModelFileAsync(local, "meshy_" + ShortId(remote_task), task, timeoutCts.Token);
        });
        return new
        {
            task = task.Id,
            kind = task.Kind,
            provider,
            remote_task,
            fetchKind = kind,
            note = "后台轮询+下载+导入中；task.status 查进度",
        };
    }

    [CliCommand("aiasset.cook-texture",
        Description = "把源贴图（png/jpg）cook 成引擎原生 .texture（TEXR）落盘并注册——AI 资产" +
                      "PBR 贴图（normal/ORM 等）进材质链的手动入口。三种预设：srgb=true = albedo " +
                      "预设（sRGB BC7）；normal=true = 法线预设（linear，BC5 自动探测）；两者都 " +
                      "false = 数据贴图预设（linear BC7，ORM/粗糙度/金属度用）。path=源贴图，" +
                      "out=输出 .texture 路径（项目根相对或绝对）。前置：引擎已加载。失败语义：" +
                      "文件不存在 NOT_FOUND；引擎未加载 NOT_READY；cook 失败 ENGINE_ERROR" +
                      "（status/nativeError 给出）。",
        Example = """{"path":"/tmp/pbr/robot_v1_orm.png","out":"Content/AiAssets/robot_v1/robot_v1_textures/robot_v1_orm.texture","srgb":false}""")]
    public object CookTextureFile(string path, string @out, bool srgb = false,
        bool normal = false, bool prefer_bc7 = true)
    {
        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
            throw CliError.NotFound($"源贴图不存在: {path}", "检查 path（png/jpg）");
        if (string.IsNullOrWhiteSpace(@out))
            throw CliError.InvalidParams("out 不能为空", "输出 .texture 路径（建议与网格同级 <stem>_textures/ 下）");
        RequireProject();
        if (!NativeEngineBridge.IsLoaded)
            throw CliError.NotReady("引擎未加载", "本命令需要引擎在线（编辑器正常启动即满足）");

        // 预设与 MeshImporterPlugin 的三套 TextureImportSettings 一致：
        // albedo=sRGB BC7 / normal=BC5 自动 / 数据贴图=linear BC7。
        var settings = normal
            ? new TextureImportSettings { IsSRGB = false, IsNormalMap = true, PreferBC7 = false }
            : new TextureImportSettings
            {
                OutputFormat = prefer_bc7 ? TextureFormat.BC7_UNORM : TextureFormat.R8G8B8A8_UNORM,
                IsSRGB = srgb,
                IsNormalMap = false,
                PreferBC7 = prefer_bc7,
            };
        var (payload, status, nativeError) = NativeEngineBridge.CookTexture(path, settings);
        if (payload == null)
            throw new CliError(CliErrorCodes.EngineError,
                $"CookTexture 失败 (status={status}, nativeError={nativeError})",
                "确认源文件是有效图片、输出目录可写；参数组合见 description");

        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(@out))!);
        TextureTexrWriter.Write(@out, payload);
        AssetRegistry.Register(@out);
        return new
        {
            path,
            @out,
            bytes = payload.Slices.Length,
            size = $"{payload.Width}x{payload.Height}",
            preset = normal ? "normal(BC5)" : srgb ? "albedo(sRGB BC7)" : "data(linear BC7)",
            note = "已落盘并注册；材质图 asset_path 指向本路径即可绑定",
        };
    }

    // ------------------------------------------------------------------ //
    // 输入校验与请求体                                                     //
    // ------------------------------------------------------------------ //

    /// <summary>校验多视图图片（存在/扩展名/单张 ≤20MB）并转 base64 data URI。</summary>
    private static string[] ValidateImages(string[] paths)
    {
        var uris = new string[paths.Length];
        for (var i = 0; i < paths.Length; i++)
        {
            var ext = Path.GetExtension(paths[i]);
            if (!File.Exists(paths[i]))
                throw CliError.NotFound($"多视图图片不存在: {paths[i]}", "检查 image_paths 的每个路径");
            if (!ImageExtensions.Contains(ext, StringComparer.OrdinalIgnoreCase))
                throw CliError.InvalidParams(
                    $"图片 {i + 1} 扩展名不受支持: {ext}（{paths[i]}）",
                    "Meshy 仅收 jpg/jpeg/png/webp");
            uris[i] = DataUriSync(paths[i], MaxImageDataBytes, $"多视图图片 {i + 1}");
        }
        return uris;
    }

    private static Dictionary<string, object?> BuildGenerationBody(
        string mode, string? prompt, string? image, string[]? dataUris,
        string? aiModel, string? artStyle, string geometryResolution, string textureResolution, bool pbr)
    {
        // v2 规范：textured 请求必须带 texture_model（meshy-7=PBR 全套，
        // meshy-n1=仅参考图 base color）；enable_pbr 替代 v1 的 should_use_pbr。
        var body = new Dictionary<string, object?>();
        switch (mode)
        {
            case "multi":
                body["image_urls"] = dataUris;
                if (!string.IsNullOrWhiteSpace(geometryResolution))
                    body["geometry_resolution"] = geometryResolution;
                break;
            case "image":
                body["image_url"] = image;
                break;
            default:
                body["prompt"] = prompt;
                if (!string.IsNullOrWhiteSpace(artStyle))
                    body["art_style"] = artStyle;
                break;
        }
        if (!string.IsNullOrWhiteSpace(aiModel))
            body["ai_model"] = aiModel;
        body["texture_model"] = pbr ? "meshy-7" : "meshy-n1";
        body["enable_pbr"] = pbr;
        if (!string.IsNullOrWhiteSpace(textureResolution))
            body["texture_resolution"] = textureResolution;
        body["target_formats"] = new[] { "glb" };
        body["topology"] = "quad";
        return body;
    }

    // ------------------------------------------------------------------ //
    // 导入核心（编辑器导入路径的 CLI 复用，骨骼优先）                      //
    // ------------------------------------------------------------------ //

    /// <summary>
    /// Cook outside the watched Content tree. Only a task that reaches the
    /// commit boundary can publish files or register assets in the project.
    /// </summary>
    private static async Task<string> ImportModelFileAsync(
        string sourcePath, string stem, TaskRegistry.TaskRecord task, CancellationToken ct)
    {
        var project = RequireProject();
        sourcePath = Path.GetFullPath(sourcePath);
        var sourceName = Path.GetFileName(sourcePath);
        var sourceStem = Path.GetFileNameWithoutExtension(sourceName);
        var destination = Path.Combine(project.ContentPath, "AiAssets", stem);
        var stagingRoot = Path.Combine(project.Path, ".Primal", $"asset-import-{Guid.NewGuid():N}");
        var staged = Path.Combine(stagingRoot, "model");
        var stagedMesh = Path.Combine(staged, sourceStem + ".mesh");
        var stagedSidecar = Path.Combine(staged, sourceStem + ".model.json");
        var settings = new GeometryImportSettings { EnableRepair = true };

        try
        {
            ct.ThrowIfCancellationRequested();
            Directory.CreateDirectory(staged);
            TaskRegistry.ReportProgress(task, 0.95, "import: cook（骨骼优先 CookCharacter，回退静态）");
            var character = new ImportedAsset();
            var skeletal = await AssetImporter.TryCookCharacterAsync(
                sourcePath, Path.ChangeExtension(stagedMesh, null), character, ct, extractionRoot: staged)
                && character.SkeletonPath != null;
            if (skeletal)
            {
                File.Copy(sourcePath, Path.Combine(staged, sourceName));
            }
            else
            {
                // A failed character cook can leave diagnostic or partial files.
                Directory.Delete(staged, recursive: true);
                Directory.CreateDirectory(staged);
                var error = await MeshImporterPlugin.CookModelAsync(
                    sourcePath, stagedMesh, settings, ct, extractionRoot: staged);
                if (error != null) throw new InvalidOperationException($"mesh import failed: {error}");
            }

            TaskRegistry.ReportProgress(task, 0.97, "import: textures + default material");
            var textures = await Task.Run(() => MeshImporterPlugin.CookReferencedTextures(
                sourcePath, staged, sourceStem, stagedSidecar, extractionRoot: staged), ct);
            ct.ThrowIfCancellationRequested();

            var finalDirectory = skeletal ? destination : Path.Combine(destination, sourceStem);
            var finalSidecar = Path.Combine(finalDirectory, Path.GetFileName(stagedSidecar));
            var finalMesh = Path.Combine(finalDirectory, Path.GetFileName(stagedMesh));
            var sidecar = JsonNode.Parse(File.ReadAllText(stagedSidecar))?.AsObject()
                ?? throw new InvalidDataException($"Unreadable cooked model: {sourceName}");
            sidecar["mesh"] = finalMesh;
            if (skeletal && !Path.GetExtension(sourcePath).Equals(".gltf", StringComparison.OrdinalIgnoreCase))
                sidecar["source"] = Path.Combine(finalDirectory, sourceName);
            File.WriteAllText(stagedSidecar, sidecar.ToJsonString(new JsonSerializerOptions { WriteIndented = true }));

            return await RunOnUiThreadAsync(() =>
            {
                ct.ThrowIfCancellationRequested();
                if (!ReferenceEquals(project, RequireProject()))
                    throw new InvalidOperationException("The project changed during the model import.");
                if (!TaskRegistry.TryBeginCommit(task))
                    throw new OperationCanceledException(ct);

                // Seed the staged settings from the latest published metadata so a
                // retry keeps the registered GUID and any existing references.
                var existingMeta = AssetImportSettingsStore.SidecarPath(finalSidecar);
                if (File.Exists(existingMeta))
                    File.Copy(existingMeta, AssetImportSettingsStore.SidecarPath(stagedSidecar), overwrite: true);
                if (!AssetImportSettingsStore.Save(stagedSidecar, settings))
                    throw new IOException($"Cannot save model import settings: {finalSidecar}");

                PublishModelFiles(staged, finalDirectory, stagingRoot + "-backup");

                // The scene importer loads the published mesh on first use.
                // Generate the material against the final project-relative texture paths.
                var publishedTextures = textures.ToDictionary(
                    item => item.Key, item => Path.Combine(finalDirectory, Path.GetRelativePath(staged, item.Value)),
                    StringComparer.OrdinalIgnoreCase);
                MeshImporterPlugin.CreateDefaultMaterial(finalDirectory, sourceStem, finalSidecar, publishedTextures);
                AssetRegistry.Register(finalSidecar);
                TaskRegistry.AddArtifact(task, finalSidecar, "sidecar");
                TaskRegistry.AddArtifact(task, finalMesh, "mesh");
                var material = MeshImporterPlugin.DefaultMaterialPath(finalDirectory, sourceStem);
                if (File.Exists(material)) TaskRegistry.AddArtifact(task, material, "material");
                if (skeletal)
                {
                    foreach (var (asset, kind) in new[] { (character.SkeletonPath, "skeleton"), (character.ClipPath, "animations") })
                        if (asset != null) TaskRegistry.AddArtifact(task, Path.Combine(finalDirectory, Path.GetFileName(asset)), kind);
                }
                TaskRegistry.ReportProgress(task, 1.0, "import: done");
                return Task.FromResult(finalSidecar);
            });
        }
        finally
        {
            DeleteImportDirectory(stagingRoot);
        }
    }

    private static void PublishModelFiles(string staged, string destination, string backupRoot)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        if (!Directory.Exists(destination))
        {
            Directory.Move(staged, destination);
            return;
        }

        var published = new Stack<(string Target, string? Backup)>();
        try
        {
            foreach (var source in Directory.GetFiles(staged, "*", SearchOption.AllDirectories))
            {
                var relative = Path.GetRelativePath(staged, source);
                var target = Path.Combine(destination, relative);
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                if (File.Exists(target))
                {
                    // Keep existing cooked textures, matching the regular reimport.
                    if (Path.GetExtension(target).Equals(".texture", StringComparison.OrdinalIgnoreCase)) continue;
                    var backup = Path.Combine(backupRoot, relative);
                    Directory.CreateDirectory(Path.GetDirectoryName(backup)!);
                    File.Replace(source, target, backup);
                    published.Push((target, backup));
                }
                else
                {
                    File.Move(source, target);
                    published.Push((target, null));
                }
            }
        }
        catch
        {
            foreach (var (target, backup) in published)
            {
                if (backup == null) File.Delete(target);
                else File.Move(backup, target, overwrite: true);
            }
            DeleteImportDirectory(backupRoot);
            throw;
        }
        DeleteImportDirectory(backupRoot);
    }

    private static void DeleteImportDirectory(string path)
    {
        try
        {
            if (Directory.Exists(path)) Directory.Delete(path, recursive: true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Logger.Warning($"Model import cleanup failed for '{path}': {ex.Message}");
        }
    }

    /// <summary>UI 线程执行异步工作（插件/导入器的引擎轮询要在 UI 线程泵任务）。</summary>
    private static async Task<T> RunOnUiThreadAsync<T>(Func<Task<T>> work)
    {
        var tcs = new TaskCompletionSource<T>(TaskCreationOptions.RunContinuationsAsynchronously);
        Dispatcher.UIThread.Post(async () =>
        {
            try
            {
                tcs.SetResult(await work());
            }
            catch (Exception ex)
            {
                tcs.SetException(ex);
            }
        });
        return await tcs.Task;
    }

    // ------------------------------------------------------------------ //
    // Meshy REST（Bearer key；提交→轮询→下载）                             //
    // ------------------------------------------------------------------ //

    /// <summary>通用任务提交：POST JSON 体，解析响应根级 result 或 id 任务号。</summary>
    private static async Task<string> MeshySubmitAsync(
        string apiKey, string url, Dictionary<string, object?> body, CancellationToken ct)
    {
        using var req = new HttpRequestMessage(HttpMethod.Post, url)
        {
            Content = new StringContent(
                JsonSerializer.Serialize(body, MeshyJson.Options),
                Encoding.UTF8, "application/json"),
        };
        req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);

        using var resp = await Http.SendAsync(req, ct);
        var text = await resp.Content.ReadAsStringAsync(ct);
        if (!resp.IsSuccessStatusCode)
            throw new InvalidOperationException($"meshy submit HTTP {(int)resp.StatusCode}: {Truncate(text)}");
        using var doc = JsonDocument.Parse(text);
        var root = doc.RootElement;
        if (root.TryGetProperty("result", out var result) &&
            result.ValueKind == JsonValueKind.String && !string.IsNullOrEmpty(result.GetString()))
            return result.GetString()!;
        // v2 创建响应直接回任务对象（id 在根级），兼容两种形态。
        if (root.TryGetProperty("id", out var id) &&
            id.ValueKind == JsonValueKind.String && !string.IsNullOrEmpty(id.GetString()))
            return id.GetString()!;
        throw new InvalidOperationException($"meshy submit 响应缺任务 id: {Truncate(text)}");
    }

    /// <summary>
    /// 生成族轮询（text/image/multi 统一经 /tasks/{id}；v1 旧形态
    /// model_urls 在根级，v2 在 output.model_urls——两者都兼容），返回 glb URL。
    /// </summary>
    private static async Task<string> MeshyPollGenerationAsync(
        string apiKey, string remoteId, TaskRegistry.TaskRecord task, CancellationToken ct)
    {
        var started = Environment.TickCount64;
        while (true)
        {
            ct.ThrowIfCancellationRequested();

            using var req = new HttpRequestMessage(HttpMethod.Get, $"{MeshyBaseUrl}/tasks/{remoteId}");
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);
            using var resp = await Http.SendAsync(req, ct);
            var text = await resp.Content.ReadAsStringAsync(ct);
            if (!resp.IsSuccessStatusCode)
                throw new InvalidOperationException($"meshy poll HTTP {(int)resp.StatusCode}: {Truncate(text)}");

            string status = "UNKNOWN";
            string? glb = null;
            try
            {
                using var doc = JsonDocument.Parse(text);
                var root = doc.RootElement;
                if (root.TryGetProperty("status", out var s) && s.ValueKind == JsonValueKind.String)
                    status = s.GetString()!;
                glb = TryFindGlbUrl(root);
            }
            catch (JsonException)
            {
                // 轮询早期响应可能不规范；下一轮再试
            }

            if (status == "SUCCEEDED" && !string.IsNullOrEmpty(glb))
                return glb!;
            if (status is "FAILED" or "EXPIRED" or "CANCELED")
                throw new InvalidOperationException($"meshy 任务 {remoteId} 终态 {status}: {Truncate(text)}");

            var elapsed = (Environment.TickCount64 - started) / 1000;
            TaskRegistry.ReportProgress(task, 0.05 + 0.65 * Math.Min(1.0, elapsed / 600.0),
                $"meshy {status} ({remoteId[..Math.Min(8, remoteId.Length)]}…, {elapsed}s)");
            await Task.Delay(TimeSpan.FromSeconds(5), ct);
        }
    }

    /// <summary>在任务对象里找 model_urls.glb（根级或 output 下，v1/v2 形态兼容）。</summary>
    private static string? TryFindGlbUrl(JsonElement root)
    {
        foreach (var scope in new[] { root,
                     root.TryGetProperty("output", out var output) ? output : default })
        {
            if (scope.ValueKind != JsonValueKind.Object) continue;
            if (scope.TryGetProperty("model_urls", out var urls) &&
                urls.ValueKind == JsonValueKind.Object &&
                urls.TryGetProperty("glb", out var g) &&
                g.ValueKind == JsonValueKind.String && !string.IsNullOrEmpty(g.GetString()))
                return g.GetString();
        }
        return null;
    }

    /// <summary>
    /// rigging 轮询（GET /openapi/v1/rigging/{id}）。SUCCEEDED 后取
    /// result.rigged_character_glb_url 与 basic_animations 的 walk/run GLB
    /// （四足或未生成时为空串/缺字段——一律按缺省跳过，不影响任务成功）。
    /// </summary>
    private static async Task<(string RiggedGlb, string? WalkGlb, string? RunGlb)> MeshyPollRigAsync(
        string apiKey, string remoteId, TaskRegistry.TaskRecord task, CancellationToken ct)
    {
        var started = Environment.TickCount64;
        while (true)
        {
            ct.ThrowIfCancellationRequested();

            using var req = new HttpRequestMessage(HttpMethod.Get, $"{MeshyRigBaseUrl}/rigging/{remoteId}");
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", apiKey);
            using var resp = await Http.SendAsync(req, ct);
            var text = await resp.Content.ReadAsStringAsync(ct);
            if (!resp.IsSuccessStatusCode)
                throw new InvalidOperationException($"meshy rig poll HTTP {(int)resp.StatusCode}: {Truncate(text)}");

            string status = "UNKNOWN";
            string? rigged = null, walk = null, run = null;
            try
            {
                using var doc = JsonDocument.Parse(text);
                var root = doc.RootElement;
                if (root.TryGetProperty("status", out var s) && s.ValueKind == JsonValueKind.String)
                    status = s.GetString()!;
                if (root.TryGetProperty("result", out var r) && r.ValueKind == JsonValueKind.Object)
                {
                    if (r.TryGetProperty("rigged_character_glb_url", out var rg) &&
                        rg.ValueKind == JsonValueKind.String)
                        rigged = rg.GetString();
                    if (r.TryGetProperty("basic_animations", out var anims) &&
                        anims.ValueKind == JsonValueKind.Object)
                    {
                        if (anims.TryGetProperty("walking_glb_url", out var w) &&
                            w.ValueKind == JsonValueKind.String)
                            walk = w.GetString();
                        if (anims.TryGetProperty("running_glb_url", out var rn) &&
                            rn.ValueKind == JsonValueKind.String)
                            run = rn.GetString();
                    }
                }
            }
            catch (JsonException)
            {
                // 轮询早期响应可能不规范；下一轮再试
            }

            if (status == "SUCCEEDED")
            {
                if (string.IsNullOrEmpty(rigged))
                    throw new InvalidOperationException(
                        $"meshy rigging 任务 {remoteId} 成功但缺 rigged_character_glb_url: {Truncate(text)}");
                return (rigged!, EmptyToNull(walk), EmptyToNull(run));
            }
            if (status is "FAILED" or "EXPIRED" or "CANCELED")
                throw new InvalidOperationException($"meshy rigging 任务 {remoteId} 终态 {status}: {Truncate(text)}");

            var elapsed = (Environment.TickCount64 - started) / 1000;
            TaskRegistry.ReportProgress(task, 0.05 + 0.65 * Math.Min(1.0, elapsed / 600.0),
                $"meshy rig {status} ({remoteId[..Math.Min(8, remoteId.Length)]}…, {elapsed}s)");
            await Task.Delay(TimeSpan.FromSeconds(5), ct);
        }
    }

    // ------------------------------------------------------------------ //
    // 后台任务骨架（LightmapCommands 模式）                               //
    // ------------------------------------------------------------------ //

    private static (TaskRegistry.TaskRecord Task, CancellationTokenSource Cts) SubmitBackground(
        string kind, string description)
    {
        // task.cancel 的取消回调连 CancellationToken；HTTP 轮询与导入都会响应。
        var cts = new CancellationTokenSource();
        var task = TaskRegistry.SubmitFromAnyThread(kind, description, cancel: () => cts.Cancel());
        return (task, cts);
    }

    private static void RunBackground(TaskRegistry.TaskRecord task, CancellationTokenSource cts,
        Func<CancellationToken, Task<object?>> work)
    {
        _ = Task.Run(async () =>
        {
            try
            {
                var result = await work(cts.Token);
                _ = result; // 产物已通过 AddArtifact 登记
                TaskRegistry.Complete(task, true);
            }
            catch (OperationCanceledException)
            {
                TaskRegistry.Complete(task, false, "已取消");
            }
            catch (Exception ex)
            {
                TaskRegistry.Complete(task, false, ex.Message);
            }
            finally
            {
                cts.Dispose();
            }
        });
    }

    // ------------------------------------------------------------------ //
    // 小工具                                                              //
    // ------------------------------------------------------------------ //

    /// <summary>本地文件 → base64 data URI（校验大小上限；Meshy image_url/model_url 直接收）。</summary>
    private static string DataUriSync(string path, long maxBytes, string what)
    {
        var len = new FileInfo(path).Length;
        if (len > maxBytes)
            throw CliError.InvalidParams(
                $"{what} 超限: {len / 1024 / 1024} MiB > {maxBytes / 1024 / 1024} MiB（{path}）",
                "压缩图片或减小分辨率后再试");
        var mime = Path.GetExtension(path).ToLowerInvariant() switch
        {
            ".png" => "image/png",
            ".webp" => "image/webp",
            ".jpg" or ".jpeg" => "image/jpeg",
            ".glb" => "model/gltf-binary",
            _ => "application/octet-stream",
        };
        return $"data:{mime};base64,{Convert.ToBase64String(File.ReadAllBytes(path))}";
    }

    private static async Task<string> DataUriAsync(
        string path, long maxBytes, string what, CancellationToken ct)
    {
        var len = new FileInfo(path).Length;
        if (len > maxBytes)
            throw CliError.InvalidParams(
                $"{what} 超限: {len / 1024 / 1024} MiB > {maxBytes / 1024 / 1024} MiB（{path}）",
                "Meshy rigging 的 model_url data URI 上限 100MB；超限请先减面");
        var buffer = await File.ReadAllBytesAsync(path, ct);
        return $"data:model/gltf-binary;base64,{Convert.ToBase64String(buffer)}";
    }

    /// <summary>下载 rig 附赠动画 GLB 到临时目录并登记 artifact（不导入——供序列重定向取用）。</summary>
    private static async Task StashAnimationAsync(
        string url, string nameHint, TaskRegistry.TaskRecord task, CancellationToken ct)
    {
        var local = await DownloadAsync(url, nameHint, task, ct);
        TaskRegistry.AddArtifact(task, local, "anim-" + (nameHint.Contains("_run_") ? "run" : "walk"));
    }

    private static async Task<string> DownloadAsync(
        string url, string nameHint, TaskRegistry.TaskRecord task, CancellationToken ct)
    {
        TaskRegistry.ReportProgress(task, 0.75, $"download: {nameHint}.glb");
        using var resp = await Http.GetAsync(url, HttpCompletionOption.ResponseHeadersRead, ct);
        resp.EnsureSuccessStatusCode();
        var total = resp.Content.Headers.ContentLength ?? -1;

        var dir = Path.Combine(Path.GetTempPath(), "primal_aiasset");
        Directory.CreateDirectory(dir);
        var file = Path.Combine(dir, $"{nameHint}_{Guid.NewGuid():N}.glb");
        await using (var fs = File.Create(file))
        await using (var src = await resp.Content.ReadAsStreamAsync(ct))
        {
            var buffer = new byte[1 << 16];
            long copied = 0;
            int read;
            while ((read = await src.ReadAsync(buffer, ct)) > 0)
            {
                await fs.WriteAsync(buffer.AsMemory(0, read), ct);
                copied += read;
                if (total > 0)
                    TaskRegistry.ReportProgress(task, 0.75 + 0.20 * copied / total,
                        $"download: {copied / 1024}/{total / 1024} KiB");
            }
        }
        return file;
    }

    private static string SanitizeName(string raw)
    {
        var sb = new StringBuilder();
        var kept = 0;
        foreach (var ch in raw.Trim())
        {
            var ok = char.IsAsciiLetterOrDigit(ch) || ch is '_' or '-';
            if (!ok || kept >= 48) continue;
            sb.Append(char.IsAsciiLetterOrDigit(ch) ? char.ToLowerInvariant(ch) : ch);
            ++kept;
        }
        return sb.Length == 0 ? "ai_asset" : sb.ToString();
    }

    private static string ShortId(string id) =>
        id.Length <= 8 ? id : id[..8];

    private static string? EmptyToNull(string? s) =>
        string.IsNullOrWhiteSpace(s) ? null : s;

    private static string Truncate(string s) =>
        s.Length <= 200 ? s : s[..200] + "…";

    private static class MeshyJson
    {
        public static readonly JsonSerializerOptions Options = new()
        {
            DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
        };
    }
}
