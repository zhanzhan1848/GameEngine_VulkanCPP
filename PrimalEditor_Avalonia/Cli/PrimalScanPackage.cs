using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Security.Cryptography;
using System.Text.Json;

namespace PrimalEditor_Avalonia.Cli;

/// <summary>
/// .primalscan 交换容器（iOS LiveScanRelighting 规划 §4 M2）。
///
/// 容器 = 版本化 ZIP：
///   manifest.json  格式版本/扫描 ID/修订/时间/米制坐标约定/文件清单(SHA-256)/稳定 ID
///   model.glb      自包含 GLB（glTF 2.0：米制、右手、Y 向上；顶点/索引/法线/材质槽）
///   scene.json     灯（类型/变换/颜色/强度/范围/阴影开关）与相机变换/投影
///
/// 写侧冻结同一修订：先写临时文件、回读校验清单与资源 SHA，再原子提交。
/// 读侧验证版本、资源大小、校验和与路径范围（拒绝绝对路径与 ".."，拒绝未申报条目），
/// 失败一律点名文件（PrimalScanException.Path）。
/// </summary>
public static class PrimalScanFormat
{
    public const int SupportedFormatVersion = 1;
    public const string ManifestEntry = "manifest.json";
    public const string ModelEntry = "model.glb";
    public const string SceneEntry = "scene.json";
    public const string FileExtension = ".primalscan";
}

/// <summary>包校验/解析失败。Message 点名出错的文件，满足「失败点名文件」验收。</summary>
public sealed class PrimalScanException : Exception
{
    /// <summary>出错的包内条目名或包路径；可以为空（容器级错误）。</summary>
    public string? Path { get; }

    public PrimalScanException(string? path, string message, Exception? inner = null)
        : base(message, inner) => Path = path;
}

/// <summary>manifest.json 的强类型投影（与磁盘 JSON 字段一一对应）。</summary>
public sealed class PrimalScanManifest
{
    public int FormatVersion { get; set; } = PrimalScanFormat.SupportedFormatVersion;
    public string ScanId { get; set; } = "";
    public int Revision { get; set; } = 1;
    public string CreatedAtUtc { get; set; } = "";
    public string Units { get; set; } = "meters";
    public string CoordinateConvention { get; set; } = "glTF-2.0-y-up-right-handed";
    public string SceneName { get; set; } = "";
    public List<PrimalScanFileEntry> Files { get; set; } = new();
}

public sealed class PrimalScanFileEntry
{
    public string Path { get; set; } = "";
    public long Bytes { get; set; }
    public string Sha256 { get; set; } = "";
}

public sealed record PrimalScanUnpackResult(
    PrimalScanManifest Manifest,
    string UnpackDir,
    /// <summary>true=已有同校验和的解包目录被复用（重复导入复用资产）。</summary>
    bool ReusedExisting);

/// <summary>
/// .primalscan 读侧：验证版本/大小/SHA-256/路径范围后原子解包。
/// </summary>
public static class PrimalScanReader
{
    public static PrimalScanManifest ReadManifestOnly(string packagePath)
    {
        using var zip = OpenPackage(packagePath);
        return ReadManifest(zip);
    }

    /// <summary>
    /// 校验整包并解包到 unpackDir。目标已存在且逐文件校验和一致时复用（重复导入），
    /// 存在但不一致时报错点名文件（同 ID 不同内容的冲突需要人工裁决，不静默覆盖）。
    /// </summary>
    public static PrimalScanUnpackResult ValidateAndUnpack(string packagePath, string unpackDir)
    {
        using var zip = OpenPackage(packagePath);
        var manifest = ReadManifest(zip);
        ValidateEntries(zip, manifest);

        if (Directory.Exists(unpackDir)) return ReuseVerified(unpackDir, manifest);

        var tmp = unpackDir + "." + Guid.NewGuid().ToString("N") + ".unpacking";
        Directory.CreateDirectory(tmp);
        try
        {
            foreach (var entry in manifest.Files)
            {
                var entryZip = zip.GetEntry(entry.Path)
                    ?? throw new PrimalScanException(entry.Path, "包内缺少清单申报的文件");
                var dest = Path.Combine(tmp, entry.Path);
                var dir = Path.GetDirectoryName(dest);
                if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                using var src = entryZip.Open();
                using var dst = File.Create(dest);
                src.CopyTo(dst);
            }
            // 原子提交：整体校验通过后才落到正式目录。
            try { Directory.Move(tmp, unpackDir); }
            catch (IOException) when (Directory.Exists(unpackDir)) { return ReuseVerified(unpackDir, manifest); }
        }
        finally
        {
            if (Directory.Exists(tmp)) Directory.Delete(tmp, recursive: true);
        }
        return new PrimalScanUnpackResult(manifest, unpackDir, ReusedExisting: false);
    }

    private static ZipArchive OpenPackage(string packagePath)
    {
        if (!File.Exists(packagePath))
            throw new PrimalScanException(packagePath, "扫描包不存在");
        try
        {
            return ZipFile.OpenRead(packagePath);
        }
        catch (InvalidDataException e)
        {
            throw new PrimalScanException(packagePath, "不是有效的 ZIP 容器（损坏包）", e);
        }
    }

    private static PrimalScanManifest ReadManifest(ZipArchive zip)
    {
        var entry = zip.GetEntry(PrimalScanFormat.ManifestEntry)
            ?? throw new PrimalScanException(PrimalScanFormat.ManifestEntry, "包内缺少 manifest.json");
        using var stream = entry.Open();
        PrimalScanManifest? manifest;
        try
        {
            manifest = JsonSerializer.Deserialize<PrimalScanManifest>(stream,
                new JsonSerializerOptions { PropertyNameCaseInsensitive = true });
        }
        catch (JsonException e)
        {
            throw new PrimalScanException(PrimalScanFormat.ManifestEntry, "manifest.json 不是有效 JSON", e);
        }
        if (manifest is null)
            throw new PrimalScanException(PrimalScanFormat.ManifestEntry, "manifest.json 解析为空");
        if (manifest.FormatVersion != PrimalScanFormat.SupportedFormatVersion)
            throw new PrimalScanException(PrimalScanFormat.ManifestEntry,
                $"不支持的格式版本 {manifest.FormatVersion}（本编辑器支持 {PrimalScanFormat.SupportedFormatVersion}）。" +
                "包可能来自更新版本的 App，请升级编辑器或改用旧修订。");
        if (string.IsNullOrWhiteSpace(manifest.ScanId) || manifest.ScanId is "." or ".." ||
            manifest.ScanId.Any(c => char.IsControl(c) || "<>:\"/\\|?*".Contains(c)))
            throw new PrimalScanException(PrimalScanFormat.ManifestEntry, "ScanId 必须是一个有效的目录名称。");
        if (manifest.Files.Count == 0)
            throw new PrimalScanException(PrimalScanFormat.ManifestEntry, "清单没有申报任何文件");
        foreach (var file in manifest.Files)
        {
            if (string.IsNullOrWhiteSpace(file.Path) || file.Sha256.Length != 64)
                throw new PrimalScanException(PrimalScanFormat.ManifestEntry,
                    $"清单条目非法（path/SHA 缺失）：{file.Path}");
            if (file.Path.Contains("..") || Path.IsPathRooted(file.Path) || file.Path.StartsWith("/"))
                throw new PrimalScanException(file.Path, "清单里的路径越出包根（拒绝绝对路径与 ..）");
        }
        return manifest;
    }

    private static void ValidateEntries(ZipArchive zip, PrimalScanManifest manifest)
    {
        var declared = new HashSet<string>(StringComparer.Ordinal)
        {
            PrimalScanFormat.ManifestEntry
        };
        foreach (var entry in manifest.Files)
        {
            declared.Add(entry.Path);
            var zipEntry = zip.GetEntry(entry.Path);
            if (zipEntry is null)
                throw new PrimalScanException(entry.Path, "包内缺少清单申报的文件");
            if (zipEntry.Length != entry.Bytes)
                throw new PrimalScanException(entry.Path,
                    $"文件大小与清单不符：包内 {zipEntry.Length} B，清单 {entry.Bytes} B");
            using var stream = zipEntry.Open();
            var sha = Convert.ToHexString(SHA256.HashData(stream));
            if (!sha.Equals(entry.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new PrimalScanException(entry.Path,
                    $"SHA-256 校验失败：包内 {sha}，清单 {entry.Sha256}");
        }
        // 未申报条目一律拒绝：清单是容器的完整内容契约。
        foreach (var zipEntry in zip.Entries)
        {
            if (zipEntry.FullName.EndsWith("/", StringComparison.Ordinal)) continue;
            if (!declared.Contains(zipEntry.FullName))
                throw new PrimalScanException(zipEntry.FullName, "包内存在清单未申报的文件");
        }
    }

    private static PrimalScanUnpackResult ReuseVerified(string dir, PrimalScanManifest manifest)
    {
        foreach (var entry in manifest.Files)
        {
            var file = Path.Combine(dir, entry.Path);
            if (!File.Exists(file)) throw new PrimalScanException(entry.Path, "当前修订的解包目录缺少文件");
            using var stream = File.OpenRead(file);
            var sha = Convert.ToHexString(SHA256.HashData(stream));
            if (stream.Length != entry.Bytes ||
                !sha.Equals(entry.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new PrimalScanException(entry.Path, "同一修订的已有文件与包中内容冲突，请使用新修订");
        }
        return new PrimalScanUnpackResult(manifest, dir, ReusedExisting: true);
    }
}

/// <summary>
/// .primalscan 写侧：已知模型（M2 小样本：桌子+纸箱+哑光色标+0.5m 尺子，
/// 两种材质，一盏点光）→ 自包含 GLB + scene.json + 清单 → 临时文件 →
/// 回读校验 → 原子提交。
/// </summary>
public static class PrimalScanWriter
{
    public const string DemoScanId = "demo-studiodesk";
    public const int DemoRevision = 2;
    internal const string DegenerateDemoGlbSha256 = "F27C0CD06527178A09EE4D5CE298A5ADBDD4894FF5C7CB5705EC36370A3FB48C";

    private static readonly (string Name, float[] Translation, float[] Scale, int Material)[] DemoEntities =
    {
        ("Ground",        new[]{ 0f, -0.05f, 0f },   new[]{ 16f, 0.1f, 16f },  0),
        ("TableTop",      new[]{ 0f, 0.72f, 0f },    new[]{ 1.2f, 0.04f, 0.7f }, 0),
        ("TableLegFL",    new[]{ -0.52f, 0.35f, -0.28f }, new[]{ 0.06f, 0.7f, 0.06f }, 0),
        ("TableLegFR",    new[]{ 0.52f, 0.35f, -0.28f },  new[]{ 0.06f, 0.7f, 0.06f }, 0),
        ("TableLegBL",    new[]{ -0.52f, 0.35f, 0.28f },  new[]{ 0.06f, 0.7f, 0.06f }, 0),
        ("TableLegBR",    new[]{ 0.52f, 0.35f, 0.28f },   new[]{ 0.06f, 0.7f, 0.06f }, 0),
        ("CardboardBox",  new[]{ 0f, 0.865f, 0.05f }, new[]{ 0.25f, 0.25f, 0.25f }, 0),
        // 0.5m 尺寸标记：尺子沿 X 恰好 0.5m，黄色哑光材质（第二种材质）。
        ("Ruler50cm",     new[]{ 0f, 0.745f, -0.25f }, new[]{ 0.5f, 0.01f, 0.03f }, 1),
    };

    private static readonly float[][] DemoMaterialColors =
    {
        new[]{ 0.82f, 0.82f, 0.82f, 1f }, // 哑光灰（地面/桌/腿/纸箱）
        new[]{ 1.0f, 0.9f, 0.1f, 1f },    // 标记黄（0.5m 尺子）
    };

    /// <summary>构建已知模型的 GLB 字节（glTF 2.0 二进制容器）。</summary>
    public static byte[] BuildDemoGlb()
    {
        // 单位立方体几何（中心在原点，±0.5），全部实体共享，节点缩放表达尺寸。
        var (positions, normals, indices, uvs) = UnitBoxGeometry();

        // GLB BIN 段布局：每个实体的 pos/nrm/uv/idx 各一个 bufferView。
        var bin = new MemoryStream();
        var views = new List<object>();
        var accessors = new List<object>();
        var meshes = new List<object>();
        var nodes = new List<object>();
        void AddView(byte[] bytes, int components, int componentSize, string type, bool indices)
        {
            while (bin.Length % 4 != 0) bin.WriteByte(0); // 4 字节对齐
            var offset = (int)bin.Length;
            bin.Write(bytes, 0, bytes.Length);
            views.Add(new Dictionary<string, object>
            {
                ["buffer"] = 0,
                ["byteOffset"] = offset,
                ["byteLength"] = bytes.Length,
            });
            var acc = new Dictionary<string, object>
            {
                ["bufferView"] = views.Count - 1,
                ["componentType"] = indices ? 5125 : 5126, // u32 / f32
                ["count"] = bytes.Length / (components * componentSize),
                ["type"] = type,
            };
            if (!indices)
            {
                // POSITION accessor 必须带 min/max；法线/UV 携带同样字段也无害。
                var min = new float[components];
                var max = new float[components];
                for (var c = 0; c < components; c++)
                {
                    min[c] = float.MaxValue;
                    max[c] = float.MinValue;
                    for (var i = c; i < bytes.Length / 4; i += components)
                    {
                        var f = BitConverter.ToSingle(bytes, i * 4);
                        min[c] = MathF.Min(min[c], f);
                        max[c] = MathF.Max(max[c], f);
                    }
                }
                acc["min"] = min;
                acc["max"] = max;
            }
            accessors.Add(acc);
        }

        var nrmBytes = new byte[normals.Length * 4];
        Buffer.BlockCopy(normals, 0, nrmBytes, 0, nrmBytes.Length);
        var idxBytes = new byte[indices.Length * 4];
        Buffer.BlockCopy(indices, 0, idxBytes, 0, idxBytes.Length);
        var uvBytes = new byte[uvs.Length * 4];
        Buffer.BlockCopy(uvs, 0, uvBytes, 0, uvBytes.Length);
        foreach (var (name, translation, scale, material) in DemoEntities)
        {
            // 每实体的几何 = 单位盒顶点 × 节点缩放（烘焙进顶点，节点只留平移——
            // M2 骨架最小可行；M3 真扫描几何天然是烘焙顶点，保持同一路径）。
            var scaledPos = new float[positions.Length];
            for (var i = 0; i < positions.Length; i += 3)
            {
                scaledPos[i] = positions[i] * scale[0] + translation[0];
                scaledPos[i + 1] = positions[i + 1] * scale[1] + translation[1];
                scaledPos[i + 2] = positions[i + 2] * scale[2] + translation[2];
            }
            var sp = new byte[scaledPos.Length * 4];
            Buffer.BlockCopy(scaledPos, 0, sp, 0, sp.Length);
            AddView(sp, 3, 4, "VEC3", indices: false);
            AddView(nrmBytes, 3, 4, "VEC3", indices: false);
            AddView(uvBytes, 2, 4, "VEC2", indices: false);
            AddView(idxBytes, 1, 4, "SCALAR", indices: true);
            var base_ = accessors.Count - 4;
            meshes.Add(new Dictionary<string, object>
            {
                ["name"] = name,
                ["primitives"] = new object[]
                {
                    new Dictionary<string, object>
                    {
                        ["attributes"] = new { POSITION = base_, NORMAL = base_ + 1, TEXCOORD_0 = base_ + 2 },
                        ["indices"] = base_ + 3,
                        ["material"] = material,
                        ["mode"] = 4,
                    }
                },
            });
            nodes.Add(new Dictionary<string, object> { ["mesh"] = meshes.Count - 1, ["name"] = name });
        }

        var gltf = new Dictionary<string, object>
        {
            ["asset"] = new { version = "2.0", generator = "PrimalEditor .primalscan M2" },
            ["scene"] = 0,
            ["scenes"] = new object[] { new { nodes = Enumerable.Range(0, nodes.Count).ToArray() } },
            ["nodes"] = nodes,
            ["meshes"] = meshes,
            ["materials"] = DemoMaterialColors.Select((c, i) => (object)new Dictionary<string, object>
            {
                ["name"] = i == 0 ? "matte-gray" : "marker-yellow",
                ["pbrMetallicRoughness"] = new
                {
                    baseColorFactor = c,
                    metallicFactor = 0f,
                    roughnessFactor = 0.9f,
                },
            }).ToArray(),
            ["accessors"] = accessors,
            ["bufferViews"] = views,
            ["buffers"] = new object[] { new { byteLength = (int)bin.Length } },
        };
        var jsonBytes = JsonSerializer.SerializeToUtf8Bytes(gltf,
            new JsonSerializerOptions { Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping });

        // GLB 容器：头(12) + JSON chunk(8+pad) + BIN chunk(8+pad)。
        var jsonPad = (int)((4 - jsonBytes.Length % 4) % 4);
        var binPad = (int)((4 - bin.Length % 4) % 4);
        var binLen = (int)bin.Length;
        var total = 12 + 8 + jsonBytes.Length + jsonPad + 8 + binLen + binPad;
        var glb = new MemoryStream();
        void U32(int v) { Span<byte> s = stackalloc byte[4]; BinaryPrimitives.WriteUInt32LittleEndian(s, (uint)v); glb.Write(s); }
        U32(0x46546C67); U32(2); U32(total);                 // glTF magic / version / total
        U32(jsonBytes.Length + jsonPad); U32(0x4E4F534A);    // JSON chunk
        glb.Write(jsonBytes);
        for (var i = 0; i < jsonPad; i++) glb.WriteByte(0x20);
        U32(binLen + binPad); U32(0x004E4942);               // BIN chunk
        bin.Position = 0;
        bin.CopyTo(glb);
        for (var i = 0; i < binPad; i++) glb.WriteByte(0);
        return glb.ToArray();
    }

    /// <summary>写已知模型示例包：GLB + scene.json + 清单，临时文件→回读校验→原子提交。</summary>
    public static PrimalScanManifest WriteDemoPackage(string outputPath)
    {
        var glb = BuildDemoGlb();
        var sceneJson = JsonSerializer.SerializeToUtf8Bytes(new Dictionary<string, object>
        {
            ["name"] = "StudioDesk",
            ["lights"] = new object[]
            {
                new Dictionary<string, object>
                {
                    ["id"] = "light-drag-0",
                    ["type"] = "point",
                    ["position"] = new[]{ 0.8, 1.25, 0.9 },
                    ["color"] = new[]{ 1.0, 1.0, 1.0 },
                    ["intensity"] = 8.0,
                    ["range"] = 8.0,
                    ["castShadow"] = true,
                }
            },
            ["camera"] = new Dictionary<string, object>
            {
                ["id"] = "camera-0",
                ["position"] = new[]{ 0.0, 1.15, -1.9 },
                ["pitchRadians"] = 0.18,
                ["fovYDegrees"] = 60,
                ["nearPlane"] = 0.1,
                ["farPlane"] = 1000.0,
            },
        });
        var manifest = new PrimalScanManifest
        {
            ScanId = DemoScanId,
            Revision = DemoRevision,
            CreatedAtUtc = DateTime.UtcNow.ToString("o"),
            SceneName = "StudioDesk",
            Files =
            {
                new PrimalScanFileEntry
                {
                    Path = PrimalScanFormat.ModelEntry,
                    Bytes = glb.Length,
                    Sha256 = Convert.ToHexString(SHA256.HashData(glb)),
                },
                new PrimalScanFileEntry
                {
                    Path = PrimalScanFormat.SceneEntry,
                    Bytes = sceneJson.Length,
                    Sha256 = Convert.ToHexString(SHA256.HashData(sceneJson)),
                },
            },
        };
        var manifestJson = JsonSerializer.SerializeToUtf8Bytes(manifest,
            new JsonSerializerOptions
            {
                Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
                WriteIndented = true,
            });

        // 冻结修订 → 临时文件 → 回读校验 → 原子提交（规划 §4 原子性要求）。
        var tmpPath = outputPath + ".tmp";
        var dir = Path.GetDirectoryName(Path.GetFullPath(outputPath));
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
        using (var zip = new ZipArchive(File.Create(tmpPath), ZipArchiveMode.Create))
        {
            void Put(string name, byte[] bytes)
            {
                var entry = zip.CreateEntry(name, CompressionLevel.Optimal);
                using var s = entry.Open();
                s.Write(bytes, 0, bytes.Length);
            }
            Put(PrimalScanFormat.ManifestEntry, manifestJson);
            Put(PrimalScanFormat.ModelEntry, glb);
            Put(PrimalScanFormat.SceneEntry, sceneJson);
        }
        PrimalScanReader.ValidateAndUnpack(tmpPath, Path.ChangeExtension(tmpPath, ".verify"));
        if (Directory.Exists(Path.ChangeExtension(tmpPath, ".verify")))
            Directory.Delete(Path.ChangeExtension(tmpPath, ".verify"), recursive: true);
        File.Move(tmpPath, outputPath, overwrite: true);
        return manifest;
    }

    /// <summary>中心在原点、±0.5 的单位立方体，每面独立法线与 UV。</summary>
    private static (float[] Positions, float[] Normals, uint[] Indices, float[] Uvs) UnitBoxGeometry()
    {
        // 每面 4 顶点独立（法线不共享）。
        float[] positions =
        {
            -0.5f,-0.5f,-0.5f,  0.5f,-0.5f,-0.5f,  0.5f,0.5f,-0.5f,  -0.5f,0.5f,-0.5f,   // -Z
            -0.5f,-0.5f, 0.5f,  0.5f,-0.5f, 0.5f,  0.5f,0.5f, 0.5f,  -0.5f,0.5f, 0.5f,   // +Z
            -0.5f,-0.5f,-0.5f, -0.5f,0.5f,-0.5f, -0.5f,0.5f, 0.5f,  -0.5f,-0.5f, 0.5f,   // -X
             0.5f,-0.5f,-0.5f,  0.5f,0.5f,-0.5f,  0.5f,0.5f, 0.5f,   0.5f,-0.5f, 0.5f,   // +X
            -0.5f,-0.5f,-0.5f, -0.5f,-0.5f, 0.5f,  0.5f,-0.5f, 0.5f,  0.5f,-0.5f,-0.5f,  // -Y
            -0.5f, 0.5f,-0.5f, -0.5f,0.5f, 0.5f,   0.5f,0.5f, 0.5f,   0.5f,0.5f,-0.5f,   // +Y
        };
        float[][] faceNormals =
        {
            new[]{ 0f, 0f, -1f }, new[]{ 0f, 0f, 1f }, new[]{ -1f, 0f, 0f },
            new[]{ 1f, 0f, 0f }, new[]{ 0f, -1f, 0f }, new[]{ 0f, 1f, 0f },
        };
        var normals = new float[24 * 3];
        for (var face = 0; face < 6; face++)
            for (var v = 0; v < 4; v++)
                for (var c = 0; c < 3; c++)
                    normals[(face * 4 + v) * 3 + c] = faceNormals[face][c];
        uint[] indices =
        {
            0,2,1, 0,3,2,       4,5,6, 4,6,7,       8,10,9, 8,11,10,
            12,13,14, 12,14,15, 16,18,17, 16,19,18, 20,21,22, 20,22,23,
        };
        float[] faceUvs = { 0f, 0f, 1f, 0f, 1f, 1f, 0f, 1f };
        var uvs = new float[6 * faceUvs.Length];
        for (var face = 0; face < 6; face++)
            faceUvs.CopyTo(uvs, face * faceUvs.Length);
        return (positions, normals, indices, uvs);
    }
}
