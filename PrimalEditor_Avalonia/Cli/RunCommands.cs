using System;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Threading;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.ViewModels;
using PrimalEditor_Avalonia.Views.Engine3D;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// Run 域命令：编辑器通道触发与工具栏 Run/Stop 按钮同一代码路径。
/// mode 三选一（§Run）：window=外部 PrimalPlayer 默认窗口（原路线）；
/// fixed=固定分辨率外部 PrimalPlayer（--width/--height/--fixed，确定性录制用）；
/// surface=不开外部进程，编辑器内嵌 render surface 切 runtime 渲染路径
/// （PipelineSetEditorMode(false)）+ 场景相机取景，record 参数转为编辑器侧
/// DispatcherTimer 逐帧捕获。run.stop 结束 surface 预览或停止 player 进程。
/// </summary>
public sealed class RunCommands
{
    [CliCommand("run.launch",
        Description = "按 mode 启动运行：" +
                      "window=导出运行时场景包并启动外部 PrimalPlayer（与工具栏 Run 按钮原路线相同）；" +
                      "world=导出整个项目，启动 Player，并以当前场景作为可切换、可存档的世界入口；" +
                      "fixed=同样外部 PrimalPlayer，但按 width/height 固定窗口分辨率且不可缩放" +
                      "（width/height 像素，16..8192，默认 1280x720）；" +
                      "surface=在编辑器视口创建默认玩家及独立跟随相机，并使用 RENDER 预设。" +
                      "renderPreset 可为 0..3（前向、延迟、延迟+阴影+AO、再加 GI），省略时沿用工具栏选择。" +
                      "surface Play 执行场景 Lua 和玩法规则，每个逻辑步后求值已打开的序列。" +
                      "返回当前试玩场景和逻辑步数、玩家稳定身份、玩家及相机的运行时实体 ID 和世界位置（米）。" +
                      "facing 为从世界 +Z 朝 +X 的偏航角（弧度），光球含世界位置、目标（米）、线性 RGB 和剩余逻辑步数。" +
                      "默认资产或玩法规则装配失败返回 ENGINE_ERROR；再次 run.launch 复用试玩实体。" +
                      "record=true 时录制逐帧 PNG（frame_%04d.png）：window/fixed 由 player 进程内捕获" +
                      "（渲染帧与捕获帧 1:1，录满 recordFrames 自动退出，0=跟随窗口关闭）；" +
                      "surface 由编辑器侧逐帧捕获（PNG 编码含 GPU WaitIdle，捕获率低于帧率，立即返回）。" +
                      "recordMetrics=true 同时写逐帧亮度 CSV。产物目录 <project>/Captures/<scene>-<时间戳>/。" +
                      "无项目/无激活场景返回 NOT_READY；player 二进制缺失返回 ENGINE_ERROR。" +
                      "window/fixed 模式本命令立即返回启动结果，不等待 player 退出" +
                      "（用 pgrep 或 Captures 目录判断录制完成）；surface 模式用 run.stop 结束。",
        Example = """{"mode":"surface","record":true,"recordFrames":60,"recordMetrics":true}""")]
    public object Launch(string mode = "window", int width = 1280, int height = 720,
        bool record = false, int recordFrames = 300, bool recordMetrics = true, int? renderPreset = null)
    {
        var worldEditor = EditorServices.WorldEditor
            ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");
        if (worldEditor.ActiveScene == null)
            throw CliError.NotReady("当前没有激活场景", "先 scene.load 或 scene.new");

        if (string.Equals(mode, "surface", StringComparison.OrdinalIgnoreCase))
        {
            if (renderPreset is { } preset)
            {
                if (preset < 0 || preset >= worldEditor.RenderModeOptions.Count)
                    throw CliError.InvalidParams("renderPreset 必须为 0..3");
                worldEditor.EditorRenderModeIndex = preset;
            }
            return LaunchInSurface(worldEditor, record, recordFrames, recordMetrics);
        }
        if (renderPreset != null)
            throw CliError.InvalidParams("renderPreset 用于 surface 模式");
        if (!string.Equals(mode, "window", StringComparison.OrdinalIgnoreCase) &&
            !string.Equals(mode, "world", StringComparison.OrdinalIgnoreCase) &&
            !string.Equals(mode, "fixed", StringComparison.OrdinalIgnoreCase))
            throw CliError.InvalidParams($"未知 mode '{mode}'",
                "有效取值: window / fixed / surface / world");

        // window/fixed：经 VM 传递（RuntimeLauncher.Run 的唯一参数源），启动后恢复原值。
        var oldMode = worldEditor.RunModeIndex;
        var oldWidth = worldEditor.RunWidth;
        var oldHeight = worldEditor.RunHeight;
        var oldRecord = worldEditor.RecordOnRun;
        var oldFrames = worldEditor.RecordFrames;
        var oldMetrics = worldEditor.RecordMetrics;
        worldEditor.RunModeIndex = mode.ToLowerInvariant() switch { "world" => 3, "fixed" => 1, _ => 0 };
        worldEditor.RunWidth = Math.Clamp(width, 16, 8192);
        worldEditor.RunHeight = Math.Clamp(height, 16, 8192);
        worldEditor.RecordOnRun = record;
        worldEditor.RecordFrames = Math.Clamp(recordFrames, 0, 100_000);
        worldEditor.RecordMetrics = recordMetrics;
        try
        {
            var config = worldEditor.Project?.BuildConfigName ?? "Debug";
            var ok = RuntimeLauncher.Run(worldEditor, config);
            if (!ok)
                throw new CliError(CliErrorCodes.EngineError,
                    "PrimalPlayer 启动失败（二进制缺失或导出失败）",
                    $"先构建目标树: cmake --build Darwin/{(string.Equals(worldEditor.TargetGraphicsApi, "Vulkan", StringComparison.OrdinalIgnoreCase) ? "DebugVulkan" : "Debug")} --target PrimalPlayer");
            var recordDir = record
                ? RuntimeLauncher.ResolveRecordDirectory(worldEditor.Project!.Path, worldEditor.ActiveScene.Name)
                : null;
            return new
            {
                launched = true,
                mode = mode.ToLowerInvariant(),
                api = worldEditor.TargetGraphicsApi,
                config,
                scene = worldEditor.ActiveScene.Name,
                resolution = string.Equals(mode, "fixed", StringComparison.OrdinalIgnoreCase)
                    ? new[] { worldEditor.RunWidth, worldEditor.RunHeight }
                    : null,
                record,
                recordDir,
                recordFrames = record ? worldEditor.RecordFrames : 0,
            };
        }
        finally
        {
            worldEditor.RunModeIndex = oldMode;
            worldEditor.RunWidth = oldWidth;
            worldEditor.RunHeight = oldHeight;
            worldEditor.RecordOnRun = oldRecord;
            worldEditor.RecordFrames = oldFrames;
            worldEditor.RecordMetrics = oldMetrics;
        }
    }

    /// <summary>surface 模式：编辑器内嵌 render surface 的 runtime 预览。</summary>
    private static object LaunchInSurface(ViewModels.WorldEditorViewModel worldEditor,
        bool record, int recordFrames, bool recordMetrics)
    {
        var viewport = EditorServices.FindViewport()
            ?? throw CliError.NotReady("3D 视口尚未创建", "打开项目并等 WorldEditor 视图就绪后重试");
        if (!viewport.IsRuntimePreview)
        {
            var trace = SurfacePlayTrace.FromEnvironment(viewport);
            try
            {
                if (!viewport.BeginRuntimePreview(worldEditor, trace == null ? null : SurfacePlayTrace.StepSeconds))
                    throw new CliError(CliErrorCodes.EngineError, "render-surface 试玩启动失败",
                        viewport.PlayStartError ?? "检查引擎日志");
            }
            catch { trace?.Dispose(); throw; }
        }

        var session = worldEditor.SceneSynchronizer;
        var scene = session.PlayScene!;
        string? recordDir = null;
        var frames = Math.Clamp(recordFrames, 0, 100_000);
        if (record && worldEditor.Project != null && frames > 0)
        {
            recordDir = RuntimeLauncher.ResolveRecordDirectory(worldEditor.Project.Path, scene.Name);
            viewport.StartPreviewFrameCapture(recordDir, frames);
        }
        var playerId = session.PlayPlayer;
        var cameraId = session.PlayCamera;
        var player = NativeEngineBridge.GetEntityPosition(playerId);
        var camera = NativeEngineBridge.GetEntityPosition(cameraId);
        return new
        {
            launched = true,
            mode = "surface",
            api = "editor viewport（与编辑器同进程同管线）",
            scene = scene.Name,
            sceneGuid = scene.Guid.Value,
            sceneStep = session.PlaySceneStep,
            playerIdentity = session.PlayPlayerIdentity,
            facing = session.PlayFacing,
            playerEntityId = playerId,
            cameraEntityId = cameraId,
            playerPosition = new[] { player.x, player.y, player.z },
            cameraPosition = new[] { camera.x, camera.y, camera.z },
            hasCharacter = session.PlayHasCharacter,
            grounded = session.PlayGrounded,
            horizontalSpeed = session.PlayHorizontalSpeed,
            animationClip = session.PlayAnimationClip,
            spawnWarning = session.PlaySpawnWarning,
            hudActive = viewport.IsPlayHudActive,
            mana = session.PlayMana,
            lightMessage = session.PlayLightMessage,
            lights = session.PlayLights.Select(orb => new
            {
                entityId = orb.Entity,
                position = new[] { orb.Position.X, orb.Position.Y, orb.Position.Z },
                target = new[] { orb.Target.X, orb.Target.Y, orb.Target.Z },
                color = new[] { orb.Color.X, orb.Color.Y, orb.Color.Z },
                landed = orb.Landed,
                stepsRemaining = orb.StepsRemaining,
            }).ToArray(),
            inputCaptured = viewport.IsPlayInputCaptured,
            renderPreset = worldEditor.EditorRenderModeIndex,
            record,
            recordDir,
            recordFrames = record ? frames : 0,
            hint = "editor.screenshot / editor.record 在预览中即捕获 runtime 画面；run.stop 结束预览",
        };
    }

    [CliCommand("run.cast-light",
        Description = "向 Render Surface 试玩角色提交一次与 Q 和 HUD 按钮相同的光球动作，按逻辑步合并重复请求。" +
                      "需要已开始试玩且角色拥有碰撞体，否则返回 NOT_READY。瞄准采用当前相机中心的世界射线，距离单位为米。" +
                      "queued 只表示已入队，下一逻辑步处理蓝量和投放失败，用 run.launch surface 查看结果。",
        Example = "{}")]
    public object CastLight()
    {
        if (EditorServices.WorldEditor?.SceneSynchronizer is not { PlayHasCharacter: true } session ||
            EditorServices.FindViewport() is not { IsRuntimePreview: true })
            throw CliError.NotReady("需要正在试玩且已建立碰撞控制器的角色", "先 run.launch surface");
        return new { queued = session.QueuePlayLight() };
    }

    [CliCommand("run.checkpoint",
        Description = "通过 Render Surface 试玩 HUD 的同一路径操作项目检查点。action 为 save 或 continue。" +
                      "save 要求角色静止且着地，continue 恢复槽中的场景、玩家世界位姿（米、弧度）、蓝量和光球。" +
                      "返回当前场景、该场景已提交的逻辑步数、玩家稳定身份和蓝量。" +
                      "未试玩或缺少角色控制器返回 NOT_READY，未知操作返回 INVALID_PARAMS。" +
                      "保存或恢复失败返回 ENGINE_ERROR，HUD 显示原因，原场景仍可玩，原有效槽保留。",
        Example = """{"action":"save"}""")]
    public object Checkpoint(string action)
    {
        if (action is not ("save" or "continue"))
            throw CliError.InvalidParams("action 必须为 save 或 continue");
        if (EditorServices.WorldEditor?.SceneSynchronizer is not { PlayHasCharacter: true } session ||
            EditorServices.FindViewport() is not { IsRuntimePreview: true } viewport)
            throw CliError.NotReady("需要正在试玩且已建立碰撞控制器的角色", "先 run.launch surface");
        if (!viewport.PlayCheckpoint(resume: action == "continue"))
            throw new CliError(CliErrorCodes.EngineError, "试玩检查点操作失败", session.PlayLightMessage);
        return new
        {
            action,
            scene = session.PlayScene!.Name,
            sceneStep = session.PlaySceneStep,
            playerIdentity = session.PlayPlayerIdentity,
            mana = session.PlayMana,
        };
    }

    [CliCommand("run.export",
        Description = "导出运行时场景包（与 Run 按钮同一生成器，不启动进程）。" +
                      "portable=true 时把引用的 cooked mesh/纹理/脚本复制进包目录 _assets/，" +
                      "行内路径改写为包相对（_assets/…）——整个 portable 目录可 zip 分发，" +
                      "Player 解析顺序=包内相对→项目根，换机解压即跑（release S1 可搬移资源包）。" +
                      "返回包路径与资产清单（files=包相对路径数组，bytes=复制总字节；非 portable 为空）。" +
                      "无项目/无激活场景返回 NOT_READY。",
        Example = """{"portable":true}""")]
    public object ExportScene(bool portable = false)
    {
        var worldEditor = EditorServices.WorldEditor
            ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");
        if (worldEditor.ActiveScene == null)
            throw CliError.NotReady("当前没有激活场景", "先 scene.load 或 scene.new");
        var projectDir = worldEditor.Project?.Path
            ?? throw CliError.NotReady("项目未加载", "先在编辑器中打开项目");

        var path = PrimalEditor_Avalonia.Content.RuntimeSceneExporter.Export(
            worldEditor.ActiveScene, projectDir, portable, Sequence.SequenceEditorState.Current)
            ?? throw new CliError(CliErrorCodes.EngineError, "运行时场景包导出失败", "查看编辑器日志");

        string[] files = Array.Empty<string>();
        long bytes = 0;
        if (portable)
        {
            var assetsDir = System.IO.Path.Combine(
                System.IO.Path.GetDirectoryName(path)!,
                PrimalEditor_Avalonia.Content.RuntimeSceneExporter.PortableAssetsDirName);
            if (System.IO.Directory.Exists(assetsDir))
            {
                files = System.IO.Directory.GetFiles(assetsDir)
                    .Select(f => $"{PrimalEditor_Avalonia.Content.RuntimeSceneExporter.PortableAssetsDirName}/{System.IO.Path.GetFileName(f)}")
                    .OrderBy(f => f, StringComparer.Ordinal)
                    .ToArray();
                bytes = files.Sum(f => new System.IO.FileInfo(System.IO.Path.Combine(assetsDir, System.IO.Path.GetFileName(f))).Length);
            }
        }
        return new { path, portable, files, bytes };
    }

    [CliCommand("run.world.export",
        Description = "将已加载项目的所有场景、稳定实体标识和运行依赖导出到 .Primal/runtime/world，" +
                      "以当前激活场景为入口，返回可搬移的 project.primalworld 路径。资源路径相对于包，" +
                      "跨场景引用按场景和实体 GUID 定位。无项目或场景返回 NOT_READY，身份冲突、悬空引用或依赖不可读返回 ENGINE_ERROR 并保留上次清单。",
        Example = "{}")]
    public object ExportWorld()
    {
        var editor = EditorServices.WorldEditor;
        if (editor?.Project is not { } project || editor.ActiveScene is not { } scene)
            throw CliError.NotReady("需要已加载项目和激活场景", "先打开项目并激活入口场景");
        try
        {
            var path = Content.RuntimeWorldExporter.Export(project, scene, entrySequence: Sequence.SequenceEditorState.Current);
            return new { path, entry = scene.Guid.Value, scenes = project.Scenes.Count };
        }
        catch (Exception ex)
        {
            throw new CliError(CliErrorCodes.EngineError, ex.Message, "修复场景或资源后重新导出");
        }
    }

    [CliCommand("run.stop",
        Description = "结束运行：surface 模式的 runtime 预览先于外部进程——预览激活时退出预览并恢复" +
                      "启动前的编辑器渲染路径、相机和叠层；" +
                      "否则停止 window/fixed 模式启动的 PrimalPlayer 进程（若有）。幂等：两者都不活跃时" +
                      "返回 stopped=false 而非错误。",
        Example = "{}")]
    public object Stop()
    {
        if (EditorServices.FindViewport() is { IsRuntimePreview: true } viewport)
        {
            viewport.EndRuntimePreview();
            return new { stopped = true, what = "render-surface runtime preview" };
        }
        var hadProcess = BuildService.IsRunning;
        BuildService.Stop();
        return new { stopped = hadProcess, what = hadProcess ? "PrimalPlayer process" : (string?)"nothing running" };
    }
}
