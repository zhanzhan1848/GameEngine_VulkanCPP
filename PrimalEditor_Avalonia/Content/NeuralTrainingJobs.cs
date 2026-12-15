using System;
using System.IO;
using System.Text.Json;
using PrimalEditor_Avalonia.GameProject;

namespace PrimalEditor_Avalonia.Content;

public sealed record NeuralTrainingJob(
    Guid ProjectGuid, Guid RunId, string InputRevision, Guid? ParentRunId, string State);

/// <summary>Persists external training work independently of the active editor project.</summary>
public static class NeuralTrainingJobs
{
    public static (NeuralTrainingJob Job, string Directory) Submit(Project project,
        string inputRevision, Guid? parentRunId = null)
    {
        if (string.IsNullOrWhiteSpace(inputRevision))
            throw new InvalidDataException("Training input revision is required.");
        if (parentRunId is { } parentId)
        {
            var parent = Read(project, parentId);
            var checkpoint = Path.Combine(RunPath(project, parentId), "checkpoint.pt");
            if (parent.InputRevision != inputRevision || parent.State == "Queued" || !File.Exists(checkpoint))
                throw new InvalidDataException("Checkpoint and training input revision must match.");
            NeuralModelStore.RejectLink(checkpoint);
        }
        var job = new NeuralTrainingJob(project.Guid.Value, Guid.NewGuid(), inputRevision, parentRunId, "Queued");
        var directory = RunPath(project, job.RunId);
        Directory.CreateDirectory(directory);
        Write(job, directory);
        return (job, directory);
    }

    public static NeuralTrainingJob Read(Project project, Guid run)
    {
        var record = Path.Combine(RunPath(project, run), "job.json");
        NeuralModelStore.RejectLink(record);
        var job = JsonSerializer.Deserialize<NeuralTrainingJob>(File.ReadAllText(record));
        if (job == null || job.ProjectGuid != project.Guid.Value || job.RunId != run)
            throw new InvalidDataException("Training run belongs to another project.");
        return job;
    }

    public static NeuralTrainingJob Cancel(Project project, Guid run) => Finish(project, run, false, "Cancelled");

    public static NeuralTrainingJob Complete(Project owner, Guid run) => Finish(owner, run, true, "Candidate");

    private static NeuralTrainingJob Finish(Project project, Guid run, bool needsCandidate, string state)
    {
        var directory = RunPath(project, run);
        // Serialize the local completion and cancellation operations for this run.
        var leasePath = Path.Combine(directory, ".job-lock");
        NeuralModelStore.RejectLink(leasePath);
        using var lease = new FileStream(leasePath, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
        var job = Read(project, run);
        if (job.State != "Queued") return job;
        if (needsCandidate)
        {
            var candidate = Path.Combine(directory, "plane_channel.pnn");
            NeuralModelStore.RejectLink(candidate);
            if (!File.Exists(candidate)) throw new InvalidDataException("Training run has no completed model payload.");
        }
        job = job with { State = state };
        Write(job, directory);
        return job;
    }

    private static string RunPath(Project project, Guid run)
    {
        if (project.Guid.Value == Guid.Empty || run == Guid.Empty)
            throw new InvalidDataException("Training requires a project and run identity.");
        var directory = Path.GetFullPath(project.Path);
        foreach (var part in new[] { "NeuralWorkspace", "jobs", run.ToString("N") })
        {
            directory = Path.Combine(directory, part);
            NeuralModelStore.RejectLink(directory);
        }
        return directory;
    }

    private static void Write(NeuralTrainingJob job, string directory)
    {
        var temp = Path.Combine(directory, $".job-{Guid.NewGuid():N}");
        try
        {
            File.WriteAllText(temp, JsonSerializer.Serialize(job));
            File.Move(temp, Path.Combine(directory, "job.json"), overwrite: true);
        }
        finally
        {
            if (File.Exists(temp)) File.Delete(temp);
        }
    }
}
