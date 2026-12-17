using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.GameProject.Documents;
using PrimalEditor_Avalonia.GameProject.Identifiers;

namespace PrimalEditor_Avalonia.Content.Prefabs;

/// <summary>Builds spawnable templates from the same component documents as editor instances.</summary>
internal static class RuntimePrefabExporter
{
    internal static IEnumerable<(string Kind, Guid Id, string File, string? Alias)> Export(
        Project project, string stage, IReadOnlyDictionary<Guid, Guid> entityOwners)
    {
        // Earlier versions of Create Prefab wrote in the project root. Imported assets live under Content.
        var files = Directory.EnumerateFiles(project.Path, "*", SearchOption.TopDirectoryOnly);
        if (Directory.Exists(project.ContentPath))
            files = files.Concat(Directory.EnumerateFiles(project.ContentPath, "*", SearchOption.AllDirectories));
        var ids = new HashSet<Guid>();
        foreach (var path in files.Where(path => path.EndsWith(".prefab", StringComparison.OrdinalIgnoreCase))
                     .OrderBy(path => path, StringComparer.Ordinal))
        {
            var prefab = PrefabSerializer.Read(path) ?? throw new InvalidDataException($"Unreadable prefab: {path}");
            // A registered asset's .meta identity is what editor references use. Legacy project-root
            // prefabs can be unregistered; their own document already carries a persistent identity.
            var id = AssetRegistry.Get(path)?.Guid ?? prefab.Guid.Value;
            if (!ids.Add(id))
                throw new InvalidDataException($"Duplicate prefab identity {id:D}: {path}");
            RuntimeWorldExporter.ValidateName(prefab.Name);
            if (prefab.Entities.Count == 0)
                throw new InvalidDataException($"Empty prefab: {path}");
            var owners = new Dictionary<Guid, Guid>(entityOwners);
            foreach (var entity in prefab.Entities)
            {
                if (entity.EntityGuid.Value == Guid.Empty)
                    throw new InvalidDataException($"Missing source entity identity in {path}");
                RuntimeWorldExporter.ValidateName(entity.Name);
                owners[entity.EntityGuid.Value] = id;
            }

            // The scene deserializer validates duplicates, parent references and cycles and keeps authored GUIDs.
            var scene = Serializer.FromSceneDocument(new SceneDocument
            {
                SceneGuid = new SceneGuid(id), Name = prefab.Name, Entities = prefab.Entities
            });
            var file = $"prefab-{id:D}.primalrun";
            RuntimeSceneExporter.ExportWorldMember(scene, project.Path, Path.Combine(stage, file), owners, null, isTemplate: true);
            yield return ("prefab", id, file, prefab.Name);
        }
    }
}
