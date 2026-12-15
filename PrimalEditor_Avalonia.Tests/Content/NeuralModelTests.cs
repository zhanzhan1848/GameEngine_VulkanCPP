using System;
using System.IO;
using System.Linq;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.GameProject;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Content;

[Collection("AssetRegistry")]
public sealed class NeuralModelTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), $"primal-neural-{Guid.NewGuid():N}");
    private readonly Guid _asset = Guid.NewGuid();

    [Fact]
    public void ModelSelectionSurvivesSaveReloadAndUndo()
    {
        var project = MakeProject("first");
        Import(project, 1);
        Import(project, 2);
        var undo = new UndoRedo();
        var first = new NeuralModelBinding(_asset, 1, false);
        var second = new NeuralModelBinding(_asset, 2, true);
        NeuralModelSelection.Set(project, undo, first);
        NeuralModelSelection.Set(project, undo, second);
        undo.Undo();
        Assert.Equal(first, project.NeuralModel);
        undo.Redo();
        Assert.Equal(second, project.NeuralModel);
        Serializer.SaveProject(project);
        Assert.Equal(second, Serializer.LoadProject(project.FullPath)?.NeuralModel);
        Assert.True(project.IsDirty);
    }

    [Fact]
    public void SameNameProjectsKeepJobsAndWeightsPrivate()
    {
        var a = MakeProject("first");
        var b = MakeProject("second");
        Import(a, 1);
        Import(b, 1);
        var binding = new NeuralModelBinding(_asset, 1, false);
        Assert.Equal(a.Guid.Value, NeuralModelStore.Resolve(a, binding).ProjectGuid);
        Assert.Equal(b.Guid.Value, NeuralModelStore.Resolve(b, binding).ProjectGuid);
        var (runA, directoryA) = NeuralTrainingJobs.Submit(a, "inputs-1");
        var (runB, directoryB) = NeuralTrainingJobs.Submit(b, "inputs-1");
        File.Copy(Weights(), Path.Combine(directoryA, "plane_channel.pnn"));
        Assert.Equal("Cancelled", NeuralTrainingJobs.Cancel(b, runB.RunId).State);
        File.Copy(Weights(), Path.Combine(directoryB, "plane_channel.pnn"));
        Assert.Equal("Cancelled", NeuralTrainingJobs.Complete(b, runB.RunId).State);
        Assert.Equal("Candidate", NeuralTrainingJobs.Complete(a, runA.RunId).State);
        Assert.ThrowsAny<IOException>(() => NeuralTrainingJobs.Read(b, runA.RunId));
        File.WriteAllText(Path.Combine(directoryA, "checkpoint.pt"), "fixture checkpoint");
        Assert.Equal(runA.RunId, NeuralTrainingJobs.Submit(a, "inputs-1", runA.RunId).Job.ParentRunId);
        Assert.Throws<InvalidDataException>(() => NeuralTrainingJobs.Submit(a, "inputs-2", runA.RunId));
        Assert.ThrowsAny<IOException>(() => NeuralTrainingJobs.Submit(b, "inputs-1", runA.RunId));
    }

    [Fact]
    public void BothBuildEntriesIncludeOnlyTheSelectedModelAndRequiredSceneVersion()
    {
        var project = MakeProject("current");
        Import(project, 1);
        Import(project, 2);
        project.NeuralModel = new NeuralModelBinding(_asset, 1, true);
        var build = BuildPipeline.ExecuteRebuild(project);
        var dependency = Assert.IsType<NeuralRuntimeDependency>(build.NeuralModel);
        Assert.True(File.Exists(Path.Combine(project.Path, ".Primal", "Build", dependency.IndexPath)));
        Assert.True(File.Exists(Path.Combine(project.Path, ".Primal", "Build", build.RuntimeScene!)));
        var world = RuntimeWorldExporter.Export(project, project.ActiveScene!);
        var firstManifest = File.ReadAllText(world);
        var bundle = FindScene(world);
        Assert.StartsWith("# primal-runtime-scene v3", File.ReadAllText(bundle));
        Assert.True(File.Exists(Path.Combine(Path.GetDirectoryName(bundle)!, NeuralModelStore.IndexName)));
        Assert.DoesNotContain(Directory.EnumerateFiles(Path.GetDirectoryName(bundle)!, "*", SearchOption.AllDirectories),
            path => path.Contains("NeuralWorkspace", StringComparison.Ordinal) || path.EndsWith(".pt", StringComparison.Ordinal));
        project.NeuralModel = new NeuralModelBinding(_asset, 2, true);
        var next = BuildPipeline.ExecuteRebuild(project);
        Assert.NotEqual(build.NeuralModel!.IndexSha256, next.NeuralModel!.IndexSha256);
        RuntimeWorldExporter.Export(project, project.ActiveScene!);
        Assert.NotEqual(firstManifest, File.ReadAllText(world));
        Assert.True(File.Exists(bundle));
        var scene = RuntimeSceneExporter.Export(project.ActiveScene, project.Path, portable: true, project: project)!;
        Assert.Contains($"neural_model \"models/{next.NeuralModel.IndexSha256}/", File.ReadAllText(scene));
    }

    [Fact]
    public void CorruptOptionalVersionFallsBackAndRequiredExportRetainsPreviousManifest()
    {
        var project = MakeProject("current");
        Import(project, 1);
        project.NeuralModel = new NeuralModelBinding(_asset, 1, true);
        var manifest = RuntimeWorldExporter.Export(project, project.ActiveScene!);
        var original = File.ReadAllText(manifest);
        var path = Path.Combine(project.ContentPath, "Neural", _asset.ToString("N"), "r1", "weights.pnn");
        File.AppendAllText(path, "tamper");
        Assert.Throws<InvalidDataException>(() => RuntimeWorldExporter.Export(project, project.ActiveScene!));
        Assert.Equal(original, File.ReadAllText(manifest));
        project.NeuralModel = project.NeuralModel with { Required = false };
        RuntimeWorldExporter.Export(project, project.ActiveScene!);
        var scene = File.ReadAllText(FindScene(manifest));
        Assert.StartsWith("# primal-runtime-scene v2", scene);
        Assert.DoesNotContain("neural_model ", scene);
    }

    private Project MakeProject(string suffix)
    {
        var project = new Project { Name = "Twin project", Path = Path.Combine(_root, suffix) };
        var scene = new Scene { Name = "Startup" };
        project.Scenes.Add(scene);
        project.ActiveScene = scene;
        return project;
    }

    private void Import(Project project, int revision)
    {
        NeuralModelStore.Import(project, Weights(), _asset, revision, "channel.xy.normalized.v1",
            "channel.velocity-pressure.normalized.v1", "Plane channel test", "GPL-3.0-only");
    }

    private static string Weights()
    {
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir != null; dir = dir.Parent)
        {
            var path = Path.Combine(dir.FullName, "EngineTest", "assets", "Neural", "PlaneChannel", "plane_channel.pnn");
            if (File.Exists(path)) return path;
        }
        throw new FileNotFoundException("Missing PINN fixture.");
    }

    private static string FindScene(string manifest)
    {
        var sceneRow = File.ReadLines(manifest).Single(line => line.StartsWith("scene ", StringComparison.Ordinal));
        return Path.Combine(Path.GetDirectoryName(manifest)!, sceneRow.Split('"')[1]);
    }

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, recursive: true);
    }
}
