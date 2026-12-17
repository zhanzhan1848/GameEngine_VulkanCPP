using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Threading.Tasks;
using System.Text.Json;
using Primal.CliFramework;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Entities;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Native;
using PrimalEditor_Avalonia.Native.Importers;
using PrimalEditor_Avalonia.ViewModels;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// .primalscan 交换包 CLI（iOS LiveScanRelighting 规划 §4 M2 编辑器接线）：
/// scan.export-demo 写已知模型小样本包（冻结交换格式）；
/// scan.import 校验+解包到项目相对路径 → 复用 MeshImporterPlugin 的 GLB 导入
/// → 经 Scene/GameEntity + UndoRedo 插入模型/灯/相机实体。
/// 相同修订重复导入复用解包资产且不重复建实体（验收：重复导入用例）。
/// </summary>
public sealed class PrimalScanCommands
{
    private readonly Func<ImportRequest, Task<ImportedAsset>> _importModel;

    public PrimalScanCommands() : this(ImportModelAsync) { }

    internal PrimalScanCommands(Func<ImportRequest, Task<ImportedAsset>> importModel)
        => _importModel = importModel;

    private static Task<ImportedAsset> ImportModelAsync(ImportRequest request)
    {
        var plugin = AssetImporterRegistry.ResolveForFile(request.SourcePath)
            ?? throw new CliError(CliErrorCodes.EngineError, "没有可导入 GLB 的插件", "检查 MeshImporterPlugin 注册");
        return plugin.RunAsync(request, progress: null, System.Threading.CancellationToken.None);
    }

    private static WorldEditorViewModel RequireWorldEditor() =>
        EditorServices.WorldEditor
        ?? throw CliError.NotReady("编辑器视图中没有世界编辑器实例", "先在编辑器中打开项目");

    private static Project RequireProject() =>
        RequireWorldEditor().Project
        ?? throw CliError.NotReady("当前没有打开的项目", "先在编辑器中打开项目（editor.ping 查看 project 字段）");

    private static Scene RequireActiveScene() =>
        EditorServices.ActiveScene
        ?? throw CliError.NotReady("当前没有激活场景", "先 scene.load 或 scene.new，再用 editor.ping 确认 scene 字段");

    [CliCommand("scan.export-demo",
        Description = "把已知模型小样本（桌子+纸箱+0.5m 尺子尺寸标记，两种材质，一盏点光+相机）写成 .primalscan " +
                      "交换包（版本化 ZIP：manifest.json + 自包含 model.glb + scene.json，全部带 SHA-256）。" +
                      "不依赖打开的项目——冻结 M2 交换格式用。临时文件→回读校验→原子提交。",
        Example = """{"path":"./studiodesk.primalscan"}""")]
    public object ExportDemo(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空", "示例: ./studiodesk.primalscan");
        var resolved = ResolveOutputPath(path!);
        var manifest = PrimalScanWriter.WriteDemoPackage(resolved);
        return new
        {
            exported = true,
            packagePath = resolved,
            manifest.ScanId,
            manifest.Revision,
            bytes = new FileInfo(resolved).Length,
            files = manifest.Files.Select(f => new { f.Path, f.Bytes, f.Sha256 }).ToArray(),
        };
    }

    [CliCommand("scan.import",
        Description = "导入 .primalscan 扫描包：校验版本/大小/SHA-256/路径范围 → 解包到 " +
                      "Content/Scans/<扫描ID>-r<修订>/（项目相对路径，随项目走）→ 复用 GLB 导入管线烘焙网格 → " +
                      "经 Scene/GameEntity + UndoRedo 插入扫描模型、点光与相机实体。相同修订重复导入复用解包资产、" +
                      "不重复建实体（返回 reused=true）。包损坏/版本不符/校验失败返回错误并点名文件。",
        Example = """{"path":"./studiodesk.primalscan"}""")]
    public async Task<object> Import(string path)
    {
        if (string.IsNullOrWhiteSpace(path))
            throw CliError.InvalidParams("path 不能为空", "示例: ./studiodesk.primalscan");
        try
        {
            return await ImportCore(ResolveOutputPath(path!));
        }
        catch (CliError) { throw; }
        catch (Exception e)
        {
            // CLI 反射调用会把异常包成 TargetInvocationException 丢失内层——
            // 在这里展开完整链，定位不再靠猜。
            var chain = new List<string>();
            for (var ex = (Exception?)e; ex != null; ex = ex.InnerException)
                chain.Add($"{ex.GetType().Name}: {ex.Message}");
            throw new CliError(CliErrorCodes.EngineError,
                "scan.import 失败：" + string.Join(" ← ", chain), "查看编辑器日志与包内容定位");
        }
    }

    private async Task<object> ImportCore(string packagePath)
    {
        var worldEditor = RequireWorldEditor();
        var project = RequireProject();
        var scene = RequireActiveScene();

        // 1. 读清单定解包目录（项目相对路径——移项目目录后重开仍可解析）。
        var manifest = PrimalScanReader.ReadManifestOnly(packagePath);
        var unpackDir = Path.Combine(project.ContentPath, "Scans",
            $"{manifest.ScanId}-r{manifest.Revision}");

        // 2. 校验+解包（目录已在且校验和一致 → 复用）。
        var unpack = PrimalScanReader.ValidateAndUnpack(packagePath, unpackDir);
        var glbPath = Path.Combine(unpack.UnpackDir, PrimalScanFormat.ModelEntry);
        var modelHash = manifest.Files.First(f => f.Path == PrimalScanFormat.ModelEntry).Sha256;
        if (manifest.ScanId == PrimalScanWriter.DemoScanId && manifest.Revision == 1 &&
            modelHash.Equals(PrimalScanWriter.DegenerateDemoGlbSha256, StringComparison.OrdinalIgnoreCase))
            throw CliError.InvalidParams("已知演示 r1 的三角形索引均为零。", "请用 scan.export-demo 重新导出 r2，再执行 scan.import。");

        // 3. 重复导入守卫：同修订实体已存在 → 复用资产，不再建实体。
        var entityName = $"{manifest.ScanId}-r{manifest.Revision}";
        var sidecar = Path.Combine(unpack.UnpackDir, "model", "model.model.json");
        var bound = FindBoundModel(scene, sidecar, entityName);
        object Reused(GameEntity existing) => new
        {
            imported = true, reused = true, entityName = existing.Name,
            unpackDir = RelativeToProject(project, unpack.UnpackDir), manifest.ScanId, manifest.Revision,
        };
        if (bound != null && File.Exists(sidecar) && File.Exists(ModelSidecar.SiblingMeshPath(sidecar)))
            return Reused(bound);

        // 4. 复用 GLB 导入管线烘焙网格（与内容浏览器同一插件）。
        var asset = await _importModel(new ImportRequest
        {
            SourcePath = glbPath,
            DestinationDir = unpack.UnpackDir,
            Subfolder = "model",
            // The scene synchronizer loads the registered mesh when it creates the entity.
            LoadMeshIntoRuntime = false,
            Settings = new PrimalEditor_Avalonia.Editors.Geometry.GeometryImportSettings(),
        });
        if (asset is not { Success: true })
            throw new CliError(CliErrorCodes.EngineError,
                $"GLB 导入失败：{asset?.ErrorMessage ?? "未知错误"}",
                "查看编辑器日志定位烘焙错误");
        var assetInfo = AssetRegistry.Register(asset.DestinationPath)
            ?? throw new CliError(CliErrorCodes.EngineError,
                $"网格资产登记失败：{asset.DestinationPath}", "检查 AssetRegistry 后端状态");
        if (bound != null)
        {
            worldEditor.SceneSynchronizer.RefreshEntityMesh(bound);
            return Reused(bound);
        }

        if (manifest.ScanId == PrimalScanWriter.DemoScanId && manifest.Revision == PrimalScanWriter.DemoRevision)
        {
            var previousName = $"{manifest.ScanId}-r1";
            var legacyDir = Path.Combine(project.ContentPath, "Scans", previousName);
            var legacyModel = FindBoundModel(scene, Path.Combine(legacyDir, "model", "model.model.json"), previousName);
            if (legacyModel != null && IsOriginalDemoUpgrade(legacyDir, modelHash))
            {
                var renderer = legacyModel.GetComponent<MeshRendererComponent>()!;
                var oldGuid = renderer.MeshGuid;
                var oldName = legacyModel.Name;
                var newName = oldName == previousName ? entityName : oldName;
                var newGuid = new AssetGuid(assetInfo.Guid);
                void Bind(AssetGuid guid, string name)
                {
                    renderer.MeshGuid = guid;
                    legacyModel.Name = name;
                    worldEditor.SceneSynchronizer.RefreshEntityMesh(legacyModel);
                    worldEditor.MarkProjectDirty();
                }
                Bind(newGuid, newName);
                worldEditor.UndoRedo.Add(new DelegateAction("Upgrade demo scan",
                    () => Bind(oldGuid, oldName), () => Bind(newGuid, newName)));
                return new
                {
                    imported = true, reused = false, upgradedFromRevision = 1, entityName = newName,
                    meshAsset = asset.DestinationPath, meshAssetGuid = assetInfo.Guid,
                    entities = new[] { newName }, unpackDir = RelativeToProject(project, unpack.UnpackDir),
                    manifest.ScanId, manifest.Revision,
                };
            }
        }

        // 5. 经 Scene/GameEntity + UndoRedo 插入实体（一次 undo 整体撤销）。
        var scanEntity = new GameEntity(entityName);
        scanEntity.Components.Add(new Transform());
        scanEntity.Components.Add(new MeshRendererComponent
        {
            MeshGuid = new AssetGuid(assetInfo.Guid),
            CastShadow = true,
            ReceiveShadow = true,
        });
        worldEditor.AddEntity(scanEntity);
        worldEditor.UndoRedo.Add(new AddEntityAction(worldEditor, scanEntity));

        // scene.json 的灯与相机 → 实体（点光默认工厂即 Point）。
        var sceneJson = File.ReadAllText(Path.Combine(unpack.UnpackDir, PrimalScanFormat.SceneEntry));
        using var doc = JsonDocument.Parse(sceneJson);
        var light = doc.RootElement.GetProperty("lights")[0];
        var lightEntity = new GameEntity("ScanPointLight");
        lightEntity.Components.Add(new Transform
        {
            PositionX = (float)light.GetProperty("position")[0].GetDouble(),
            PositionY = (float)light.GetProperty("position")[1].GetDouble(),
            PositionZ = (float)light.GetProperty("position")[2].GetDouble(),
        });
        lightEntity.Components.Add(new LightComponent
        {
            LightType = LightType.Point,
            Intensity = (float)light.GetProperty("intensity").GetDouble(),
            Range = (float)light.GetProperty("range").GetDouble(),
            CastShadow = light.GetProperty("castShadow").GetBoolean(),
            ColorR = (float)light.GetProperty("color")[0].GetDouble(),
            ColorG = (float)light.GetProperty("color")[1].GetDouble(),
            ColorB = (float)light.GetProperty("color")[2].GetDouble(),
        });
        worldEditor.AddEntity(lightEntity);
        worldEditor.UndoRedo.Add(new AddEntityAction(worldEditor, lightEntity));

        var camera = doc.RootElement.GetProperty("camera");
        var cameraDescriptor = EntityFactory.Find(EntityKind.Camera)
            ?? throw new CliError(CliErrorCodes.EngineError, "缺少 Camera 实体工厂", "检查 EntityFactory 注册");
        var cameraEntity = cameraDescriptor.CreateEntity();
        cameraEntity.Name = "ScanCamera";
        var camTransform = cameraEntity.GetTransform();
        if (camTransform != null)
        {
            camTransform.PositionX = (float)camera.GetProperty("position")[0].GetDouble();
            camTransform.PositionY = (float)camera.GetProperty("position")[1].GetDouble();
            camTransform.PositionZ = (float)camera.GetProperty("position")[2].GetDouble();
            camTransform.RotationX = (float)camera.GetProperty("pitchRadians").GetDouble();
        }
        worldEditor.AddEntity(cameraEntity);
        worldEditor.UndoRedo.Add(new AddEntityAction(worldEditor, cameraEntity));

        worldEditor.MarkProjectDirty();

        return new
        {
            imported = true,
            reused = false,
            entityName,
            meshAsset = asset.DestinationPath,
            meshAssetGuid = assetInfo.Guid,
            entities = new[] { scanEntity.Name, lightEntity.Name, cameraEntity.Name },
            unpackDir = RelativeToProject(project, unpack.UnpackDir),
            manifest.ScanId,
            manifest.Revision,
        };
    }

    private static GameEntity? FindBoundModel(Scene scene, string sidecar, string defaultName)
    {
        var asset = AssetRegistry.Get(sidecar);
        if (asset == null) return null;
        var matches = RuntimeSceneExporter.Enumerate(scene.Entities)
            .Where(entity => entity.GetComponent<MeshRendererComponent>()?.MeshGuid.Value == asset.Guid).ToArray();
        return matches.FirstOrDefault(entity => entity.Name == defaultName) ?? (matches.Length == 1 ? matches[0] : null);
    }

    private static bool IsOriginalDemoUpgrade(string legacyDir, string newHash)
    {
        var oldPath = Path.Combine(legacyDir, PrimalScanFormat.ModelEntry);
        if (!File.Exists(oldPath)) return false;
        using var oldModel = File.OpenRead(oldPath);
        return Convert.ToHexString(SHA256.HashData(oldModel)) == PrimalScanWriter.DegenerateDemoGlbSha256 &&
            newHash.Equals(Convert.ToHexString(SHA256.HashData(PrimalScanWriter.BuildDemoGlb())), StringComparison.OrdinalIgnoreCase);
    }

    private static string ResolveOutputPath(string path)
    {
        if (Path.IsPathRooted(path)) return path;
        var projectRoot = EditorServices.WorldEditor?.Project?.Path;
        return Path.GetFullPath(path, Path.GetFullPath(projectRoot ?? Directory.GetCurrentDirectory()));
    }

    private static string RelativeToProject(Project project, string fullPath)
    {
        return Path.GetRelativePath(project.ContentPath, fullPath);
    }
}
