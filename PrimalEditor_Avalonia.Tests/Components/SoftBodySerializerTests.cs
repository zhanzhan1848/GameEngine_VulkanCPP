using System.Linq;
using System.Text.Json;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.GameProject.Documents;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Components;

/// <summary>SB3 — SoftBodyComponent scene save/load + stable discriminator.</summary>
public sealed class SoftBodySerializerTests
{
    [Fact]
    public void Scene_RoundTripsSoftBodyFields()
    {
        using var temp = new TemporaryProject();
        var scene = new Scene("Soft");
        var entity = new GameEntity("Banner");
        entity.Components.Add(new SoftBodyComponent
        {
            Preset = "catch_net",
            RestPlane = 1,
            Nx = 11,
            Ny = 11,
            WidthM = 1.2f,
            HeightM = 1.2f,
            WindWorldMpsZ = 3f,
            Iterations = 7,
            FallbackPolicy = 1,
            ConfigVersion = 3,
        });
        scene.Entities.Add(entity);
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var restored = Serializer.LoadScene(path)!.Entities.Single().GetComponent<SoftBodyComponent>();

        Assert.NotNull(restored);
        Assert.Equal(SoftBodyComponent.CurrentVersion, restored!.Version);
        Assert.Equal("catch_net", restored.Preset);
        Assert.Equal(1u, restored.RestPlane);
        Assert.Equal(11u, restored.Nx);
        Assert.Equal(1.2f, restored.WidthM);
        Assert.Equal(3f, restored.WindWorldMpsZ);
        Assert.Equal(7u, restored.Iterations);
        Assert.Equal(1u, restored.FallbackPolicy);
        Assert.Equal(3u, restored.ConfigVersion);
        Assert.True(restored.IsEnabled);
    }

    [Fact]
    public void SceneDocument_WritesStableSoftBodyDiscriminator()
    {
        var entity = new GameEntity("Cloth");
        entity.Components.Add(SoftBodyComponent.FromPreset("hanging_sheet"));
        var scene = new Scene("Discriminator") { Entities = { entity } };

        var json = JsonSerializer.Serialize(Serializer.ToSceneDocument(scene), SceneDocument.JsonOptions);
        var parsed = JsonDocument.Parse(json);

        var component = parsed.RootElement.GetProperty("Entities")[0].GetProperty("Components")[0];
        Assert.Equal("softbody", component.GetProperty("$type").GetString());
    }

    [Fact]
    public void FromPreset_RejectsUnknown()
    {
        Assert.Throws<System.ArgumentOutOfRangeException>(() => SoftBodyComponent.FromPreset("rope"));
    }

    [Fact]
    public void ResolveRuntimeMode_MarksReplayWithoutClaimingLiveSolve()
    {
        Assert.Equal("live", SoftBodyComponent.ResolveRuntimeMode(true, 0));
        Assert.Equal("strict_failed", SoftBodyComponent.ResolveRuntimeMode(false, 0));
        Assert.Equal("static_pose", SoftBodyComponent.ResolveRuntimeMode(false, 1));
        Assert.Equal("cached_replay", SoftBodyComponent.ResolveRuntimeMode(false, 2));
    }

    [Fact]
    public void Topology_NxNyBelowTwo_IsRefusedWithHint()
    {
        // A04: topology refusal before cook / materialize.
        var soft = SoftBodyComponent.FromPreset("custom");
        soft.Nx = 1;
        soft.Ny = 8;
        Assert.False(soft.TryValidateTopology(out var reason));
        Assert.Contains("≥ 2", reason);
        Assert.Contains("nx/ny", reason);

        soft.Nx = 8;
        soft.WidthM = 0f;
        Assert.False(soft.TryValidateTopology(out reason));
        Assert.Contains("width_m", reason);

        soft.WidthM = 1f;
        soft.AreaDensityKgM2 = 0f;
        Assert.False(soft.TryValidateTopology(out reason));
        Assert.Contains("density", reason);

        soft.AreaDensityKgM2 = 0.3f;
        soft.Iterations = 0;
        Assert.False(soft.TryValidateTopology(out reason));
        Assert.Contains("iterations", reason);

        soft.Iterations = 5;
        Assert.True(soft.TryValidateTopology(out reason));
        Assert.Equal(string.Empty, reason);
    }

    [Fact]
    public void Scene_SaveReload_PreservesSoftBodyAfterFieldEdit()
    {
        // A02 lite: document edit → save → reload keeps SoftBody (no engine).
        using var temp = new TemporaryProject();
        var scene = new Scene("SoftEdit");
        var entity = new GameEntity("Cloth");
        var soft = SoftBodyComponent.FromPreset("hanging_sheet");
        soft.WindWorldMpsZ = 2.5f;
        soft.DampingPerS = 0.2f;
        soft.ConfigVersion = 2;
        entity.Components.Add(soft);
        scene.Entities.Add(entity);
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var reloaded = Serializer.LoadScene(path)!;
        var restored = reloaded.Entities.Single().GetComponent<SoftBodyComponent>();
        Assert.NotNull(restored);
        Assert.Equal("hanging_sheet", restored!.Preset);
        Assert.Equal(2.5f, restored.WindWorldMpsZ);
        Assert.Equal(0.2f, restored.DampingPerS);
        Assert.Equal(2u, restored.ConfigVersion);

        // Second edit + save must not drop SoftBody or invent a second component.
        restored.WindWorldMpsX = 1f;
        restored.ConfigVersion++;
        Serializer.SaveScene(reloaded, path);
        var again = Serializer.LoadScene(path)!.Entities.Single();
        Assert.Single(again.Components.OfType<SoftBodyComponent>());
        var soft2 = again.GetComponent<SoftBodyComponent>()!;
        Assert.Equal(1f, soft2.WindWorldMpsX);
        Assert.Equal(3u, soft2.ConfigVersion);
    }
}
