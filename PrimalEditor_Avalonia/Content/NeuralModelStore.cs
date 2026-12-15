using System;
using System.Buffers.Binary;
using System.IO;
using System.Security.Cryptography;
using System.Text.Json;
using PrimalEditor_Avalonia.GameProject;

namespace PrimalEditor_Avalonia.Content;

public sealed record NeuralModelBinding(Guid AssetGuid, int Revision, bool Required);

public sealed record NeuralModelDescriptor(
    int SchemaVersion, Guid ProjectGuid, Guid AssetGuid, int Revision,
    int FormatVersion, string FeatureSchema, string OutputSchema,
    string Source, string License, string PayloadSha256);

public sealed record NeuralRuntimeDependency(string IndexPath, string IndexSha256, bool Required);

/// <summary>Stores immutable model revisions in the project that imported them.</summary>
public static class NeuralModelStore
{
    private const string DescriptorName = "model.neural.json";
    private const string WeightName = "weights.pnn";
    public const string IndexName = "neural-model.index";
    private static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = true };

    public static NeuralModelDescriptor Import(Project project, string package, Guid asset,
        int revision, string featureSchema, string outputSchema, string source, string license)
    {
        if (project.Guid.Value == Guid.Empty || asset == Guid.Empty || revision < 1 ||
            string.IsNullOrWhiteSpace(featureSchema) || string.IsNullOrWhiteSpace(outputSchema) ||
            string.IsNullOrWhiteSpace(source) || string.IsNullOrWhiteSpace(license))
            throw new InvalidDataException("Neural import requires a project, revision, schemas, source and license.");

        var binding = new NeuralModelBinding(asset, revision, false);
        var destination = RevisionPath(project, binding);
        var parent = Path.GetDirectoryName(destination)!;
        Directory.CreateDirectory(parent);
        var stage = Directory.CreateDirectory(Path.Combine(parent, $".import-{Guid.NewGuid():N}")).FullName;
        try
        {
            var weights = Path.Combine(stage, WeightName);
            File.Copy(package, weights);
            var descriptor = new NeuralModelDescriptor(1, project.Guid.Value, asset, revision,
                FormatVersion(weights), featureSchema, outputSchema, source, license, Hash(weights));
            File.WriteAllText(Path.Combine(stage, DescriptorName), JsonSerializer.Serialize(descriptor, JsonOptions));
            Directory.Move(stage, destination);
            return descriptor;
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
        }
    }

    public static NeuralModelDescriptor Resolve(Project project, NeuralModelBinding binding)
    {
        var directory = RevisionPath(project, binding);
        var file = Path.Combine(directory, DescriptorName);
        var weights = Path.Combine(directory, WeightName);
        RejectLink(file);
        RejectLink(weights);
        var model = JsonSerializer.Deserialize<NeuralModelDescriptor>(File.ReadAllText(file), JsonOptions)
            ?? throw new InvalidDataException($"Missing neural model descriptor in {directory}.");
        if (model.SchemaVersion != 1 || model.ProjectGuid != project.Guid.Value ||
            model.AssetGuid != binding.AssetGuid || model.Revision != binding.Revision ||
            model.FormatVersion != FormatVersion(weights) || model.PayloadSha256 != Hash(weights))
            throw new InvalidDataException($"Neural model {binding.AssetGuid:D} revision {binding.Revision} has an invalid identity or payload.");
        return model;
    }

    public static NeuralModelDescriptor Inspect(Project project, string path)
    {
        var model = JsonSerializer.Deserialize<NeuralModelDescriptor>(File.ReadAllText(path), JsonOptions)
            ?? throw new InvalidDataException("Missing neural model descriptor.");
        var binding = new NeuralModelBinding(model.AssetGuid, model.Revision, false);
        var expected = Path.Combine(RevisionPath(project, binding), DescriptorName);
        if (Path.GetFullPath(path) != expected)
            throw new InvalidDataException("The asset does not belong to this project's neural model store.");
        return Resolve(project, binding);
    }

    /// <summary>Stages the selected CPU model in an immutable runtime bundle.</summary>
    public static NeuralRuntimeDependency? Stage(Project project, string output)
    {
        if (project.NeuralModel is not { } binding) return null;
        NeuralModelDescriptor model;
        try
        {
            model = Resolve(project, binding);
            if (model.FormatVersion != 3 || model.FeatureSchema != "channel.xy.normalized.v1" ||
                model.OutputSchema != "channel.velocity-pressure.normalized.v1")
                throw new InvalidDataException("The portable CPU package requires a qualified dense channel model.");
        }
        catch (Exception error) when (!binding.Required &&
            error is InvalidDataException or IOException or JsonException or UnauthorizedAccessException)
        {
            Common.Logger.Warning($"[Neural] Optional model unavailable: {error.Message}");
            return null;
        }

        var files = RevisionPath(project, binding);
        var directory = Path.Combine(output, "neural");
        Directory.CreateDirectory(directory);
        var weights = Path.Combine(directory, WeightName);
        File.Copy(Path.Combine(files, WeightName), weights, overwrite: true);
        if (Hash(weights) != model.PayloadSha256)
            throw new InvalidDataException("Neural model payload changed during packaging.");
        File.WriteAllText(Path.Combine(directory, DescriptorName),
            JsonSerializer.Serialize(model, JsonOptions));
        var index = Path.Combine(output, IndexName);
        File.WriteAllText(index,
            $"# primal-neural-model v1\n{(binding.Required ? "required" : "optional")}\n" +
            $"{model.ProjectGuid:D} {model.AssetGuid:D} {model.Revision}\n" +
            $"{Hash(Path.Combine(directory, DescriptorName))} {model.PayloadSha256}\n");
        return new NeuralRuntimeDependency(IndexName, Hash(index), binding.Required);
    }

    public static NeuralRuntimeDependency? Publish(Project project, string output)
    {
        if (project.NeuralModel == null) return null;
        var root = Path.Combine(output, "models");
        Directory.CreateDirectory(root);
        var stage = Directory.CreateDirectory(Path.Combine(root, $".stage-{Guid.NewGuid():N}")).FullName;
        try
        {
            var dependency = Stage(project, stage);
            if (dependency == null) return null;
            var bundle = Path.Combine(root, dependency.IndexSha256);
            try
            {
                Directory.Move(stage, bundle);
            }
            catch (IOException) when (Directory.Exists(bundle))
            {
                foreach (var file in Directory.EnumerateFiles(stage, "*", SearchOption.AllDirectories))
                {
                    var target = Path.Combine(bundle, Path.GetRelativePath(stage, file));
                    if (File.Exists(target) && Hash(file) == Hash(target)) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                    File.Move(file, target, overwrite: true);
                }
            }
            return dependency with { IndexPath = $"models/{dependency.IndexSha256}/{IndexName}" };
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
        }
    }

    internal static string RevisionPath(Project project, NeuralModelBinding binding)
    {
        if (binding.AssetGuid == Guid.Empty || binding.Revision < 1)
            throw new InvalidDataException("Invalid neural model binding.");
        var path = Path.GetFullPath(project.Path);
        foreach (var part in new[] { "Content", "Neural", binding.AssetGuid.ToString("N"), $"r{binding.Revision}" })
        {
            path = Path.Combine(path, part);
            RejectLink(path);
        }
        return path;
    }

    internal static void RejectLink(string path)
    {
        if ((File.Exists(path) || Directory.Exists(path)) &&
            File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint))
            throw new InvalidDataException("Neural asset storage must stay within the project.");
    }

    private static int FormatVersion(string path)
    {
        using var file = File.OpenRead(path);
        Span<byte> header = stackalloc byte[8];
        file.ReadExactly(header);
        var version = BinaryPrimitives.ReadInt32LittleEndian(header[4..]);
        if (BinaryPrimitives.ReadUInt32LittleEndian(header) != 0x31574E50 || version is < 1 or > 3)
            throw new InvalidDataException("Expected a supported .pnn model.");
        return version;
    }

    private static string Hash(string path)
    {
        using var file = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(file)).ToLowerInvariant();
    }
}
