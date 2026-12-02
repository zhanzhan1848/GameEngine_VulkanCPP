using System;
using System.Buffers.Binary;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Numerics;
using System.Security.Cryptography;
using System.Text.Json;
using PrimalEditor_Avalonia.Cli;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Cli;

/// <summary>
/// .primalscan 容器验收（M2：写包→读取→损坏包→重复导入用例）。
/// 编辑器实体导入接线属下一片；本文件覆盖容器层全部验收语义。
/// </summary>
public sealed class PrimalScanPackageTests : IDisposable
{
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "primalscan_tests", Guid.NewGuid().ToString("N"));

    public void Dispose()
    {
        if (Directory.Exists(_dir)) Directory.Delete(_dir, recursive: true);
    }

    public PrimalScanPackageTests() => Directory.CreateDirectory(_dir);

    [Fact]
    public void WriteDemoPackage_CreatesZipWithManifestModelScene()
    {
        var path = Path.Combine(_dir, "demo.primalscan");
        var manifest = PrimalScanWriter.WriteDemoPackage(path);

        Assert.True(File.Exists(path));
        Assert.Equal("demo-studiodesk", manifest.ScanId);
        Assert.Equal(2, manifest.Revision);
        Assert.Equal(2, manifest.Files.Count);
        Assert.Contains(manifest.Files, f => f.Path == PrimalScanFormat.ModelEntry);
        Assert.Contains(manifest.Files, f => f.Path == PrimalScanFormat.SceneEntry);

        using var zip = ZipFile.OpenRead(path);
        Assert.NotNull(zip.GetEntry(PrimalScanFormat.ManifestEntry));
        Assert.NotNull(zip.GetEntry(PrimalScanFormat.ModelEntry));
        Assert.NotNull(zip.GetEntry(PrimalScanFormat.SceneEntry));
    }

    [Fact]
    public void Glb_IsValidGlTF_WithTwoMaterialsAndHalfMeterRuler()
    {
        var glb = PrimalScanWriter.BuildDemoGlb();

        // GLB 头：magic/version/total 长度自洽。
        Assert.Equal(0x46546C67u, BinaryPrimitives.ReadUInt32LittleEndian(glb));
        Assert.Equal(2u, BinaryPrimitives.ReadUInt32LittleEndian(glb.AsSpan(4)));
        var total = BinaryPrimitives.ReadUInt32LittleEndian(glb.AsSpan(8));
        Assert.Equal((uint)glb.Length, total);

        // JSON chunk 可解析，结构与 M2 小样本契约一致。
        var jsonLen = BinaryPrimitives.ReadInt32LittleEndian(glb.AsSpan(12));
        var json = System.Text.Encoding.UTF8.GetString(glb, 20, jsonLen);
        using var doc = JsonDocument.Parse(json);
        var root = doc.RootElement;
        Assert.Equal("2.0", root.GetProperty("asset").GetProperty("version").GetString());
        Assert.Equal(2, root.GetProperty("materials").GetArrayLength()); // 两种材质
        var ruler = root.GetProperty("nodes")
            .EnumerateArray().First(n => n.GetProperty("name").GetString() == "Ruler50cm");
        var meshIdx = ruler.GetProperty("mesh").GetInt32();
        // 0.5m 尺寸标记：尺子实体 X 跨度 = 1（单位盒）×烘焙缩放 0.5，由 accessor
        // max-min 验证（米制约定自证，无需外部长度）。
        var prim = root.GetProperty("meshes")[meshIdx].GetProperty("primitives")[0];
        var posAcc = root.GetProperty("accessors")[prim.GetProperty("attributes").GetProperty("POSITION").GetInt32()];
        var spanX = posAcc.GetProperty("max")[0].GetDouble() - posAcc.GetProperty("min")[0].GetDouble();
        Assert.Equal(0.5, spanX, 3);

        int binStart = 20 + jsonLen + 8;
        int Offset(JsonElement accessor) => binStart + root.GetProperty("bufferViews")[accessor.GetProperty("bufferView").GetInt32()]
            .GetProperty("byteOffset").GetInt32();
        float FloatAt(int at) => BinaryPrimitives.ReadSingleLittleEndian(glb.AsSpan(at));
        Vector3 VectorAt(int start, int index) => new(FloatAt(start + index * 12), FloatAt(start + index * 12 + 4), FloatAt(start + index * 12 + 8));
        foreach (var model in root.GetProperty("meshes").EnumerateArray())
        {
            var primitive = Assert.Single(model.GetProperty("primitives").EnumerateArray());
            var accessors = root.GetProperty("accessors");
            var attrs = primitive.GetProperty("attributes");
            var pos = accessors[attrs.GetProperty("POSITION").GetInt32()];
            var normalStart = Offset(accessors[attrs.GetProperty("NORMAL").GetInt32()]);
            var uvStart = Offset(accessors[attrs.GetProperty("TEXCOORD_0").GetInt32()]);
            var indices = accessors[primitive.GetProperty("indices").GetInt32()];
            var positionStart = Offset(pos);
            var indexStart = Offset(indices);
            int IndexAt(int i) => BinaryPrimitives.ReadInt32LittleEndian(glb.AsSpan(indexStart + i * 4));
            Vector2 UvAt(int i) => new(FloatAt(uvStart + i * 8), FloatAt(uvStart + i * 8 + 4));
            Assert.Equal(36, indices.GetProperty("count").GetInt32());
            for (int i = 0; i < 36; i += 3)
            {
                int a = IndexAt(i), b = IndexAt(i + 1), c = IndexAt(i + 2);
                foreach (int index in new[] { a, b, c }) Assert.InRange(index, 0, pos.GetProperty("count").GetInt32() - 1);
                var edge1 = VectorAt(positionStart, b) - VectorAt(positionStart, a);
                var edge2 = VectorAt(positionStart, c) - VectorAt(positionStart, a);
                Assert.True(Vector3.Dot(Vector3.Cross(edge1, edge2), VectorAt(normalStart, a)) > 0);
                var du = UvAt(b) - UvAt(a);
                var dv = UvAt(c) - UvAt(a);
                Assert.True(Math.Abs(du.X * dv.Y - du.Y * dv.X) > 0);
            }
        }
    }

    [Fact]
    public void ValidateAndUnpack_Roundtrip_MatchesManifestShas()
    {
        var path = Path.Combine(_dir, "demo.primalscan");
        var written = PrimalScanWriter.WriteDemoPackage(path);
        var unpackDir = Path.Combine(_dir, "unpack");

        var result = PrimalScanReader.ValidateAndUnpack(path, unpackDir);

        Assert.False(result.ReusedExisting);
        Assert.Equal(written.ScanId, result.Manifest.ScanId);
        foreach (var entry in result.Manifest.Files)
        {
            var file = Path.Combine(unpackDir, entry.Path);
            Assert.True(File.Exists(file), entry.Path);
            using var stream = File.OpenRead(file);
            var sha = Convert.ToHexString(SHA256.HashData(stream));
            Assert.Equal(entry.Sha256, sha, ignoreCase: true);
        }
    }

    [Fact]
    public void ValidateAndUnpack_DuplicateImport_ReusesExistingUnpack()
    {
        var path = Path.Combine(_dir, "demo.primalscan");
        PrimalScanWriter.WriteDemoPackage(path);
        var unpackDir = Path.Combine(_dir, "unpack");

        var first = PrimalScanReader.ValidateAndUnpack(path, unpackDir);
        var second = PrimalScanReader.ValidateAndUnpack(path, unpackDir);

        Assert.False(first.ReusedExisting);
        Assert.True(second.ReusedExisting);
    }

    [Fact]
    public void ConflictingRevision_PreservesExistingAssets()
    {
        var package = Path.Combine(_dir, "demo.primalscan");
        PrimalScanWriter.WriteDemoPackage(package);
        var unpack = Path.Combine(_dir, "unpack");
        PrimalScanReader.ValidateAndUnpack(package, unpack);
        var model = Path.Combine(unpack, "model.glb");
        File.WriteAllText(model, "different local model");
        var cooked = Path.Combine(unpack, "model.mesh");
        File.WriteAllText(cooked, "keep");
        var conflict = Assert.Throws<PrimalScanException>(() => PrimalScanReader.ValidateAndUnpack(package, unpack));
        Assert.Equal("model.glb", conflict.Path);
        Assert.Equal("different local model", File.ReadAllText(model));
        Assert.Equal("keep", File.ReadAllText(cooked));
    }

    [Fact]
    public void ScanId_MustBeOneDirectoryName()
    {
        var path = Path.Combine(_dir, "invalid-id.primalscan");
        using (var zip = ZipFile.Open(path, ZipArchiveMode.Create))
        using (var stream = zip.CreateEntry(PrimalScanFormat.ManifestEntry).Open())
            JsonSerializer.Serialize(stream, new PrimalScanManifest { ScanId = "desk/left" });
        var error = Assert.Throws<PrimalScanException>(() => PrimalScanReader.ReadManifestOnly(path));
        Assert.Equal(PrimalScanFormat.ManifestEntry, error.Path);
        Assert.Contains("ScanId", error.Message);
    }

    [Fact]
    public void CorruptedModelEntry_FailsNamingFile()
    {
        var path = Path.Combine(_dir, "corrupt.primalscan");
        PrimalScanWriter.WriteDemoPackage(path);

        // 篡改 model.glb 里的一个字节（改动包内容但保持 ZIP 结构有效）。
        var bytes = File.ReadAllBytes(path);
        using (var zip = new ZipArchive(File.Create(path + ".rewrite"), ZipArchiveMode.Create))
        {
            using var src = ZipFile.OpenRead(path);
            foreach (var entry in src.Entries)
            {
                var target = zip.CreateEntry(entry.FullName);
                using var from = entry.Open();
                using var to = target.Open();
                if (entry.FullName == PrimalScanFormat.ModelEntry)
                {
                    var buf = new byte[entry.Length];
                    var read = 0;
                    while (read < buf.Length)
                    {
                        var n = from.Read(buf, read, buf.Length - read);
                        if (n <= 0) break;
                        read += n;
                    }
                    buf[buf.Length / 2] ^= 0xFF; // 翻转中段一字节
                    to.Write(buf, 0, buf.Length);
                }
                else
                {
                    from.CopyTo(to);
                }
            }
        }
        File.Delete(path);
        File.Move(path + ".rewrite", path);

        var ex = Assert.Throws<PrimalScanException>(() =>
            PrimalScanReader.ValidateAndUnpack(path, Path.Combine(_dir, "unpack2")));
        Assert.Equal(PrimalScanFormat.ModelEntry, ex.Path);
        Assert.Contains("SHA-256", ex.Message);
    }

    [Fact]
    public void TraversalEntry_InManifest_IsRejected()
    {
        var path = Path.Combine(_dir, "evil.primalscan");
        using (var zip = new ZipArchive(File.Create(path), ZipArchiveMode.Create))
        {
            var manifest = new PrimalScanManifest
            {
                ScanId = "evil",
                Files = { new PrimalScanFileEntry { Path = "../escaped.bin", Bytes = 1, Sha256 = new string('0', 64) } },
            };
            var entry = zip.CreateEntry(PrimalScanFormat.ManifestEntry);
            using (var s = entry.Open())
            {
                s.Write(JsonSerializer.SerializeToUtf8Bytes(manifest));
            }
            var payload = zip.CreateEntry("../escaped.bin");
            using (var s = payload.Open()) s.WriteByte(0x42);
        }

        var ex = Assert.Throws<PrimalScanException>(() =>
            PrimalScanReader.ValidateAndUnpack(path, Path.Combine(_dir, "unpack3")));
        Assert.Equal("../escaped.bin", ex.Path);
        Assert.Contains("越出包根", ex.Message);
    }

    [Fact]
    public void UndeclaredEntry_IsRejected()
    {
        var path = Path.Combine(_dir, "extra.primalscan");
        var good = Path.Combine(_dir, "good.primalscan");
        PrimalScanWriter.WriteDemoPackage(good);
        using (var srcZip = ZipFile.OpenRead(good))
        using (var zip = new ZipArchive(File.Create(path), ZipArchiveMode.Create))
        {
            foreach (var entry in srcZip.Entries)
            {
                var target = zip.CreateEntry(entry.FullName);
                using var from = entry.Open();
                using var to = target.Open();
                from.CopyTo(to);
            }
            var smuggled = zip.CreateEntry("smuggled.bin");
            using var sm = smuggled.Open();
            sm.WriteByte(0x1);
        }

        var ex = Assert.Throws<PrimalScanException>(() =>
            PrimalScanReader.ValidateAndUnpack(path, Path.Combine(_dir, "unpack4")));
        Assert.Equal("smuggled.bin", ex.Path);
    }

    [Fact]
    public void UnsupportedFormatVersion_FailsNamingVersion()
    {
        var path = Path.Combine(_dir, "future.primalscan");
        using (var zip = new ZipArchive(File.Create(path), ZipArchiveMode.Create))
        {
            var manifest = new PrimalScanManifest { ScanId = "future", FormatVersion = 99 };
            var entry = zip.CreateEntry(PrimalScanFormat.ManifestEntry);
            using (var s = entry.Open())
                s.Write(JsonSerializer.SerializeToUtf8Bytes(manifest));
        }

        var ex = Assert.Throws<PrimalScanException>(() =>
            PrimalScanReader.ValidateAndUnpack(path, Path.Combine(_dir, "unpack5")));
        Assert.Contains("99", ex.Message);
    }
}
