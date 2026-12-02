using System.Linq;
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
    }
}
