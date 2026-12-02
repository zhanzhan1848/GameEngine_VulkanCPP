using System.Linq;
using System.Numerics;
using System.Threading.Tasks;
using PrimalEditor_Avalonia.Cli;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.Tests.Cli;
using MeshGeometry = PrimalEditor_Avalonia.Editors.Geometry.Geometry;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Native;

public sealed class PrimalScanNativeImportTests : PrimalScanImportFixture
{
    [Fact]
    public async Task ScanImport_CooksRealGeometryAndReusesRegisteredMesh()
    {
        var sidecarPath = await ImportAndVerifyReuse(new PrimalScanCommands());
        var sidecar = Assert.IsType<ModelSidecar>(ModelSidecar.Load(sidecarPath));
        Assert.Contains(sidecar.Submeshes, part => part.VertexCount > 0 && part.IndexCount > 0);
        var geometry = new MeshGeometry();
        Assert.True(geometry.Load(ModelSidecar.SiblingMeshPath(sidecarPath)));
        Assert.Equal(sidecar.Submeshes.Select(part => (part.Name, (int)part.VertexCount, (int)part.IndexCount)),
            geometry.LODs.SelectMany(lod => lod.Meshes).Select(part => (part.Name, part.VertexCount, part.IndexCount)));

        var meshes = geometry.LODs.SelectMany(lod => lod.Meshes).ToArray();
        var min = new Vector3(float.PositiveInfinity);
        var max = new Vector3(float.NegativeInfinity);
        double area = 0;
        foreach (var part in sidecar.Submeshes.Where(part => part.LodId == uint.MaxValue))
        {
            var mesh = meshes[part.MeshIndex];
            var positions = mesh.GetPositionsAsFloat3();
            var indices = mesh.GetIndicesAsInt();
            Vector3 Position(int i) => new(positions[3 * i], positions[3 * i + 1], positions[3 * i + 2]);
            for (int i = 0; i < indices.Length; i += 3)
            {
                var a = Position(indices[i]);
                var b = Position(indices[i + 1]);
                var c = Position(indices[i + 2]);
                var doubleArea = Vector3.Cross(b - a, c - a).Length();
                Assert.True(doubleArea > 0);
                area += 0.5 * doubleArea;
                min = Vector3.Min(min, Vector3.Min(a, Vector3.Min(b, c)));
                max = Vector3.Max(max, Vector3.Max(a, Vector3.Max(b, c)));
            }
        }
        // Sum of the eight authored box surface areas, in square metres.
        Assert.Equal(521.3484, area, precision: 3);
        Assert.Equal(16f, max.X - min.X, 3);
        Assert.Equal(16f, max.Z - min.Z, 3);
        Assert.Equal(1.09f, max.Y - min.Y, 3);
    }
}
