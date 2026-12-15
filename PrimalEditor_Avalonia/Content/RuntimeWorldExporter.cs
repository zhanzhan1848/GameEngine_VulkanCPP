using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Sequence;

namespace PrimalEditor_Avalonia.Content;

/// <summary>Publishes immutable scene bundles, then replaces the project manifest as one operation.</summary>
public static class RuntimeWorldExporter
{
    public const string ManifestName = "project.primalworld";

    public static string Export(Project project, Scene entry, string? outputDirectory = null,
        SequenceDocument? entrySequence = null)
    {
        if (project.Guid.Value == Guid.Empty || !project.Scenes.Contains(entry))
            throw new InvalidDataException("World export requires a project identity and an entry scene in this project.");

        var entityOwners = new Dictionary<Guid, Guid>();
        var sceneIds = new HashSet<Guid>();
        foreach (var scene in project.Scenes)
        {
            if (scene.AwaitingPayload)
                throw new InvalidDataException($"Scene {scene.Guid.Value:D} could not be loaded from {Serializer.ScenePath(project, scene.Guid)}");
            ValidateName(scene.Name);
            var sceneId = scene.Guid.Value;
            if (sceneId == Guid.Empty || !sceneIds.Add(sceneId))
                throw new InvalidDataException($"Empty or duplicate scene identity {sceneId:D} in '{scene.Name}'");
            foreach (var entity in RuntimeSceneExporter.Enumerate(scene.Entities))
            {
                var id = entity.EntityGuid.Value;
                ValidateName(entity.Name);
                if (id == Guid.Empty || !entityOwners.TryAdd(id, sceneId))
                    throw new InvalidDataException($"Empty or duplicate entity identity {id:D} in scene '{scene.Name}'");
            }
        }

        var output = Path.GetFullPath(outputDirectory ?? Path.Combine(project.Path, ".Primal", "runtime", "world"));
        Directory.CreateDirectory(output);
        var stage = Directory.CreateDirectory(Path.Combine(output, $".stage-{Guid.NewGuid():N}")).FullName;
        var manifestTemp = Path.Combine(output, $".manifest-{Guid.NewGuid():N}.tmp");
        try
        {
            var neural = NeuralModelStore.Stage(project, stage);
            var rows = new List<(string Kind, Guid Id, string File, string? Alias)>();
            foreach (var scene in project.Scenes)
            {
                var file = $"scene-{scene.Guid.Value:D}.primalrun";
                RuntimeSceneExporter.ExportWorldMember(scene, project.Path, Path.Combine(stage, file),
                    entityOwners, scene == entry ? entrySequence : null, neural: neural);
                rows.Add(("scene", scene.Guid.Value, file, null));
            }

            rows.AddRange(Prefabs.RuntimePrefabExporter.Export(project, stage, entityOwners));
            var bundle = BundleHash(stage);
            var dataDir = Path.Combine(output, "data");
            Directory.CreateDirectory(dataDir);
            var published = Path.Combine(dataDir, bundle);
            try { Directory.Move(stage, published); }
            catch (IOException) when (Directory.Exists(published))
            {
                // Repair truncated or removed payloads as well as reusing intact previous exports.
                foreach (var file in Directory.EnumerateFiles(stage, "*", SearchOption.AllDirectories))
                {
                    var target = Path.Combine(published, Path.GetRelativePath(stage, file));
                    if (File.Exists(target) && FileHash(file).SequenceEqual(FileHash(target))) continue;
                    Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                    File.Move(file, target, overwrite: true);
                }
            }

            var manifest = new StringBuilder("# primal-runtime-world v1\n");
            manifest.Append("project ").Append(project.Guid.Value.ToString("D")).Append('\n');
            manifest.Append("entry ").Append(entry.Guid.Value.ToString("D")).Append('\n');
            foreach (var row in rows)
            {
                manifest.Append(row.Kind).Append(' ').Append(row.Id.ToString("D"))
                    .Append(" \"data/").Append(bundle).Append('/').Append(row.File).Append('"');
                if (row.Alias != null) manifest.Append(" \"").Append(row.Alias.Replace("\\", "\\\\")).Append('"');
                manifest.Append('\n');
            }

            File.WriteAllText(manifestTemp, manifest.ToString());
            var path = Path.Combine(output, ManifestName);
            File.Move(manifestTemp, path, overwrite: true);
            return path;
        }
        finally
        {
            if (Directory.Exists(stage)) Directory.Delete(stage, recursive: true);
            if (File.Exists(manifestTemp)) File.Delete(manifestTemp);
        }
    }

    internal static void ValidateName(string name)
    {
        if (string.IsNullOrWhiteSpace(name) || name.Any(c => c is '"' or '\r' or '\n' || char.IsControl(c)))
            throw new InvalidDataException($"Empty name, quote or control character in runtime package name '{name}'");
    }

    private static string BundleHash(string directory)
    {
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (var path in Directory.EnumerateFiles(directory, "*", SearchOption.AllDirectories)
                     .OrderBy(path => path, StringComparer.Ordinal))
        {
            var relative = Path.GetRelativePath(directory, path).Replace('\\', '/');
            digest.AppendData(Encoding.UTF8.GetBytes(relative + "\0"));
            digest.AppendData(FileHash(path));
        }
        return Convert.ToHexString(digest.GetHashAndReset()).ToLowerInvariant();
    }

    private static byte[] FileHash(string path)
    {
        using var stream = File.OpenRead(path);
        return SHA256.HashData(stream);
    }
}
