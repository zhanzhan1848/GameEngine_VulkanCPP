using System;
using System.IO;
using System.Text.Json;
using System.Threading.Tasks;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

public sealed class CliNeuralJobTests
{
    [Fact]
    public async Task TrainingStatusCancelAndResumeFollowProjectOwnership()
    {
        var root = Path.Combine(Path.GetTempPath(), $"primal-neural-cli-{Guid.NewGuid():N}");
        var a = new Project { Name = "Same name", Path = Path.Combine(root, "a") };
        var b = new Project { Name = "Same name", Path = Path.Combine(root, "b") };
        var registry = new CliCommandRegistry();
        registry.Register(new NeuralCommands());

        Task<CliResponse> Invoke(string verb, object args) => registry.InvokeAsync(new()
        {
            Id = "training",
            Verb = verb,
            Params = JsonSerializer.SerializeToElement(args),
        });

        try
        {
            EditorServices.WorldEditorOverride = new WorldEditorViewModel { Project = a };
            var submit = await Invoke("neural.job.submit", new { inputRevision = "v1" });
            Assert.True(submit.Ok);
            var payload = submit.Data!.Value;
            var runId = payload.GetProperty("job").GetProperty("RunId").GetGuid();
            var directory = payload.GetProperty("directory").GetString()!;
            File.WriteAllText(Path.Combine(directory, "checkpoint.pt"), "checkpoint fixture");

            EditorServices.WorldEditorOverride = new WorldEditorViewModel { Project = b };
            Assert.False((await Invoke("neural.job.status", new { runId })).Ok);
            Assert.False((await Invoke("neural.job.cancel", new { runId })).Ok);
            EditorServices.WorldEditorOverride = new WorldEditorViewModel { Project = a };
            var resumed = await Invoke("neural.job.submit", new { inputRevision = "v1", parentRunId = runId });
            Assert.True(resumed.Ok);
            Assert.Equal(runId, resumed.Data!.Value.GetProperty("job").GetProperty("ParentRunId").GetGuid());
            Assert.True((await Invoke("neural.job.cancel", new { runId })).Ok);
            var completed = await Invoke("neural.job.complete", new { runId });
            Assert.True(completed.Ok);
            Assert.Equal("Cancelled", completed.Data!.Value.GetProperty("State").GetString());
        }
        finally
        {
            EditorServices.WorldEditorOverride = null;
            if (Directory.Exists(root)) Directory.Delete(root, recursive: true);
        }
    }
}
