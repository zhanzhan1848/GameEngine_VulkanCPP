using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Native;

public enum AssetType
{
    Unknown,
    Folder,
    Texture,
    Mesh,
    Model,
    Audio,
    Script,
    Material,
    Shader,
    Prefab,
    ParticlePreset,
    PfxEmitter,
    Pcg,
    Sequence,
    UiDocument,
}

public class ImportedAsset
{
    public string SourcePath { get; set; } = string.Empty;
    public string DestinationPath { get; set; } = string.Empty;
    public AssetType Type { get; set; }
    public ulong NativeHandle { get; set; }
    public int Width { get; set; }
    public int Height { get; set; }
    public bool Success { get; set; }
    public string? ErrorMessage { get; set; }

    // ---- character-animation S1（CookCharacter 产物/报告镜像）----
    /// <summary>骨骼资产（.skel）路径；仅骨骼化导入成功时非空。</summary>
    public string? SkeletonPath { get; set; }
    /// <summary>动画片段集合（.anims）路径；仅骨骼化导入成功时非空。</summary>
    public string? ClipPath { get; set; }
    /// <summary>.anims 内片段数（report.json 的 clips）。</summary>
    public int ClipCount { get; set; }
    /// <summary>cook 报告摘要：成功=joints/skinVertices/clips；失败=errorCode/location/message。</summary>
    public string? ImportReport { get; set; }
}

public static class AssetImporter
{
    private static readonly HashSet<string> TextureExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".png", ".jpg", ".jpeg", ".tga", ".bmp", ".dds", ".hdr", ".exr", ".ktx", ".ktx2"
    };

    private static readonly HashSet<string> MeshExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".fbx", ".obj", ".gltf", ".glb", ".dae", ".blend"
    };

    private static readonly HashSet<string> AudioExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".wav", ".mp3", ".ogg", ".flac"
    };

    private static readonly HashSet<string> ScriptExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".py", ".lua", ".cs"
    };

    private const int MeshPollTimeoutMs = 300_000;   // 2026-12-09：AI 生成大模型（数十万面/
                                                   // 400MB 级 .mesh）运行时加载超 60s，超时即触发昂贵的静态重 cook 兜底——放宽到 5 分钟
    private const int MeshPollIntervalMs = 50;

    public static AssetType DetectType(string filePath)
    {
        var ext = Path.GetExtension(filePath);
        if (TextureExtensions.Contains(ext)) return AssetType.Texture;
        if (MeshExtensions.Contains(ext)) return AssetType.Mesh;
        if (AudioExtensions.Contains(ext)) return AssetType.Audio;
        if (ScriptExtensions.Contains(ext)) return AssetType.Script;
        return AssetType.Unknown;
    }

    public static async Task<ImportedAsset?> ImportAsync(
        string sourcePath, string projectContentPath, string? subfolder = null)
    {
        if (!File.Exists(sourcePath))
        {
            Logger.Error($"Asset not found: {sourcePath}");
            return null;
        }

        var type = DetectType(sourcePath);
        var fileName = Path.GetFileName(sourcePath);

        var destDir = string.IsNullOrEmpty(subfolder)
            ? projectContentPath
            : Path.Combine(projectContentPath, subfolder);

        Directory.CreateDirectory(destDir);
        var destPath = Path.Combine(destDir, fileName);

        try
        {
            File.Copy(sourcePath, destPath, overwrite: true);
        }
        catch (Exception ex)
        {
            Logger.Error($"Failed to copy asset: {fileName}", ex);
            return new ImportedAsset
            {
                SourcePath = sourcePath,
                DestinationPath = destPath,
                Type = type,
                Success = false,
                ErrorMessage = ex.Message,
            };
        }

        var asset = new ImportedAsset
        {
            SourcePath = sourcePath,
            DestinationPath = destPath,
            Type = type,
            Success = true,
        };

        if (!NativeEngineBridge.IsLoaded)
        {
            Logger.Info($"Imported (no engine): {fileName} → {subfolder ?? "Content"}");
            return asset;
        }

        if (type == AssetType.Texture)
        {
            var result = await Task.Run(() => NativeEngineBridge.ImportTexture(destPath));
            if (result.HasValue && result.Value.Success != 0)
            {
                asset.NativeHandle = result.Value.Handle;
                asset.Width = (int)result.Value.Width;
                asset.Height = (int)result.Value.Height;
                Logger.Info($"Imported texture: {fileName} ({asset.Width}x{asset.Height})");
            }
            else
            {
                var err = result?.ErrorMessage;
                asset.ErrorMessage = string.IsNullOrEmpty(err)
                    ? "GPU upload failed"
                    : $"GPU upload failed: {err}";
                asset.Success = false;
                Logger.Warning($"Texture import failed: {fileName} — {asset.ErrorMessage}");
            }
        }
        else if (type == AssetType.Mesh)
        {
            var cookedPath = Path.ChangeExtension(destPath, ".mesh");

            // character-animation S1：导入策略=「对 glb/gltf/fbx 一律先 CookCharacter，
            // 成功则以 CookCharacter 的 .mesh 为准并跳过 CookMesh；失败则回退既有
            // CookMesh 静态路径」。理由：无骨骼的静态 glb/gltf/fbx 会被 CookCharacter
            // 以 errorCode=4 (no_skeleton) 拒绝——若按「CookMesh 先行、CookCharacter
            // 失败即置败」的顺序，所有静态 glTF/FBX 导入都会被误报失败（既有行为
            // 回归）。先试 CookCharacter + 失败回退静态路径，静态导入的成败语义与
            // 产物保持不变，骨骼文件则一次拿到骨骼版 .mesh + .skel/.anims。
            var cookedByCharacter = await TryCookCharacterAsync(
                destPath, Path.ChangeExtension(cookedPath, null), asset);

            if (!cookedByCharacter)
            {
                var ok = await Task.Run(() => NativeEngineBridge.CookMesh(destPath, cookedPath));
                if (!ok)
                {
                    asset.ErrorMessage = "ContentTools cooking failed";
                    asset.Success = false;
                    Logger.Warning($"Mesh cooking failed: {fileName}");
                    return asset;
                }
            }

            var requestId = NativeEngineBridge.ImportMesh(cookedPath);
            if (requestId == 0)
            {
                asset.ErrorMessage = "Mesh loader rejected the request (job system down?)";
                asset.Success = false;
                Logger.Warning($"Mesh import failed: {fileName} — loader rejected the request");
                return asset;
            }

            Logger.Debug($"Mesh import queued: {fileName} → {Path.GetFileName(cookedPath)} (request {requestId})");

            var (meshContentId, finalStatus) = await WaitForMeshAsync(requestId);
            if (finalStatus == NativeEngineBridge.MeshImportResultStatus.Success)
            {
                asset.NativeHandle = meshContentId;
                Logger.Info($"Imported mesh: {fileName} → {Path.GetFileName(cookedPath)} (mesh_content_id: 0x{meshContentId:X})");
            }
            else
            {
                asset.ErrorMessage = finalStatus switch
                {
                    NativeEngineBridge.MeshImportResultStatus.Failed => "Engine create_resource() returned invalid_id",
                    NativeEngineBridge.MeshImportResultStatus.NotFound => "Internal: request id lost (engine reloaded?)",
                    _ => $"Mesh import timed out after {MeshPollTimeoutMs / 1000}s"
                };
                asset.Success = false;
                Logger.Warning($"Mesh import failed: {fileName} — {asset.ErrorMessage}");
            }
        }
        else
        {
            Logger.Info($"Imported (no native loader): {fileName}");
        }

        return asset;
    }

    internal static async Task<bool> TryCookCharacterAsync(string sourcePath, string outputPrefix,
        ImportedAsset asset, CancellationToken cancellationToken = default, string? extractionRoot = null)
    {
        var extension = Path.GetExtension(sourcePath);
        if (!extension.Equals(".glb", StringComparison.OrdinalIgnoreCase) &&
            !extension.Equals(".gltf", StringComparison.OrdinalIgnoreCase) &&
            !extension.Equals(".fbx", StringComparison.OrdinalIgnoreCase))
            return false;

        var cooked = await Task.Run(
            () => NativeEngineBridge.CookCharacter(sourcePath, outputPrefix, extractionRoot), cancellationToken);
        cancellationToken.ThrowIfCancellationRequested();
        ApplyCharacterCookReport(asset, outputPrefix);
        return cooked;
    }

    /// <summary>
    /// character-animation S1：读取 CookCharacter 写下的
    /// &lt;prefix&gt;.skel.report.json 并把摘要填进 asset。成功（ok=true）：
    /// 记录 .skel/.anims 路径 + joints/skinVertices/clips 计数（Info 日志）；
    /// 失败：ImportReport = errorCode/location/message（Warning 日志）——
    /// 调用方随后回退 CookMesh 静态路径，导入成败仍由静态路径决定，
    /// 报告内容仅作呈现（B03 门禁的最小可用形态）。报告缺失/损坏只降级为
    /// 一条 ImportReport 文本，绝不抛出（导入路径不能因报告可读性中断）。
    /// </summary>
    private static void ApplyCharacterCookReport(ImportedAsset asset, string outputPrefix)
    {
        var reportPath = outputPrefix + ".skel.report.json";
        var stem = Path.GetFileName(outputPrefix);
        try
        {
            if (!File.Exists(reportPath))
            {
                asset.ImportReport = $"skeletal cook report missing: {Path.GetFileName(reportPath)}";
                Logger.Warning($"Character cook failed: {stem} — {asset.ImportReport}");
                return;
            }

            using var document = System.Text.Json.JsonDocument.Parse(File.ReadAllText(reportPath));
            var root = document.RootElement;
            if (root.TryGetProperty("ok", out var okProperty) && okProperty.GetBoolean())
            {
                asset.SkeletonPath = outputPrefix + ".skel";
                asset.ClipPath = outputPrefix + ".anims";
                asset.ClipCount = TryGetInt(root, "clips");
                var joints = TryGetInt(root, "joints");
                var skinVertices = TryGetInt(root, "skinVertices");
                asset.ImportReport = $"character cook ok: joints={joints}, skinVertices={skinVertices}, clips={asset.ClipCount}";
                Logger.Info($"Character cooked: {stem} — {asset.ImportReport} " +
                            $"(.skel/.anims: {Path.GetFileName(asset.SkeletonPath)} / {Path.GetFileName(asset.ClipPath)})");
                return;
            }

            var code = root.TryGetProperty("errorCode", out var errorCode) ? errorCode.GetUInt32() : 0u;
            var location = root.TryGetProperty("location", out var locationProperty) ? locationProperty.GetString() : "";
            var message = root.TryGetProperty("message", out var messageProperty) ? messageProperty.GetString() : "";
            asset.ImportReport = $"skeletal cook failed (errorCode={code}, location={location}): {message}";
            Logger.Warning($"Character cook failed: {stem} — {asset.ImportReport}（回退静态网格导入）");
        }
        catch (Exception ex)
        {
            asset.ImportReport = $"skeletal cook report unreadable: {ex.Message}";
            Logger.Warning($"Character cook failed: {stem} — {asset.ImportReport}");
        }
    }

    private static int TryGetInt(System.Text.Json.JsonElement root, string property)
        => root.TryGetProperty(property, out var value) && value.ValueKind == System.Text.Json.JsonValueKind.Number
            ? value.GetInt32()
            : 0;

    private static async Task<(ulong meshContentId, NativeEngineBridge.MeshImportResultStatus status)> WaitForMeshAsync(ulong requestId)
    {
        var deadline = DateTime.UtcNow.AddMilliseconds(MeshPollTimeoutMs);
        while (DateTime.UtcNow < deadline)
        {
            NativeEngineBridge.TickMainThreadJobs();
            var (meshId, status) = NativeEngineBridge.TryGetMeshImportResult(requestId);
            if (status != NativeEngineBridge.MeshImportResultStatus.Pending)
                return (meshId, status);
            await Task.Delay(MeshPollIntervalMs);
        }
        return (0, NativeEngineBridge.MeshImportResultStatus.Pending);
    }

    public static async Task<List<ImportedAsset>> ImportDirectoryAsync(
        string sourceDir, string projectContentPath, string? subfolder = null)
    {
        var results = new List<ImportedAsset>();
        if (!Directory.Exists(sourceDir)) return results;

        var files = Directory.GetFiles(sourceDir);
        foreach (var file in files)
        {
            if (DetectType(file) == AssetType.Unknown) continue;
            var asset = await ImportAsync(file, projectContentPath, subfolder);
            if (asset != null) results.Add(asset);
        }
        return results;
    }
}