using System;
using System.IO;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Common;

internal static class IosSampleDeployment
{
    internal static readonly Guid ProjectId = new("8f2c11a4-5d30-4e18-9a7b-2c41f6d3e501");

    internal static bool Start(WorldEditorViewModel editor)
    {
        if (!editor.IsIosSample || editor.Project == null || editor.ActiveScene == null)
            throw new InvalidOperationException("请打开 LiveScanRelighting 示例并选择要测试的场景。");
        var root = RuntimeLauncher.ResolveRepoRoot();
        var projectScript = Path.Combine(editor.Project.Path, "scripts", "ios_deploy.sh");
        var script = File.Exists(projectScript) ? projectScript :
            root == null ? null : Path.Combine(root, "scripts", "ios_deploy.sh");
        if (script == null || !File.Exists(script))
            throw new FileNotFoundException("找不到项目或引擎中的 iOS 部署脚本。");

        var snapshot = Directory.CreateTempSubdirectory("primal-ios-scene-");
        void Cleanup()
        {
            try { snapshot.Delete(recursive: true); }
            catch (IOException ex) { Logger.Warning($"[iOS] 清理临时导出失败：{ex.Message}"); }
        }

        bool started = false;
        try
        {
            var scene = RuntimeSceneExporter.Export(editor.ActiveScene, editor.Project.Path, portable: true,
                sequence: Sequence.SequenceEditorState.Current, portableOutputDirectory: snapshot.FullName)
                ?? throw new IOException("导出当前场景失败。");
            var entry = Path.Combine(snapshot.FullName, "active.primalrun");
            if (scene != entry) File.Move(scene, entry);
            var config = editor.Project.BuildConfigName.StartsWith("Release", StringComparison.OrdinalIgnoreCase)
                ? "Release" : "Debug";
            var command = new BuildCommand("/bin/bash",
                new[] { script, "deploy", snapshot.FullName, config }, editor.Project.Path);
            started = BuildService.StartProcess(command, "iOS deploy", Cleanup);
            if (!started) throw new InvalidOperationException("部署进程未启动，请查看编辑器日志。");
            return true;
        }
        finally
        {
            if (!started) Cleanup();
        }
    }
}
