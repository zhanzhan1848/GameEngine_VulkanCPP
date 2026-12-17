using System;
using System.Linq;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.GameProject;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Content;

/// <summary>
/// Prefab 创建/实例化路径的往返测试（规划 §6.2 A4）：
/// 实体 → EntityDocument → InstantiateEntityDocuments。
/// </summary>
public sealed class PrefabRoundTripTests
{
    [Fact]
    public void Instantiate_PreservesComponentsAndHierarchy()
    {
        var parent = new GameEntity("Parent");
        parent.Components.Add(new Transform
        {
            PositionX = 1f, PositionY = 2f, PositionZ = 3f,
        });
        parent.Components.Add(new LightComponent
        {
            LightType = LightType.Point,
            Intensity = 7f,
        });
        var child = new GameEntity("Child");
        child.Components.Add(new CameraComponent { FieldOfViewDegrees = 45f });
        parent.Children.Add(child);
        child.Parent = parent;

        var documents = PrimalEditor_Avalonia.GameProject.Serializer.ToEntityDocuments(new[] { parent });
        Assert.Equal(2, documents.Count);

        var roots = PrimalEditor_Avalonia.GameProject.Serializer.InstantiateEntityDocuments(
            documents, reassignGuids: true);

        var clone = roots.Single();
        Assert.NotEqual(parent.EntityGuid, clone.EntityGuid);
        Assert.Equal("Parent", clone.Name);

        var transform = clone.GetTransform();
        Assert.NotNull(transform);
        Assert.Equal(1f, transform!.PositionX);
        Assert.Equal(3f, transform.PositionZ);

        var light = clone.GetComponent<LightComponent>();
        Assert.NotNull(light);
        Assert.Equal(7f, light!.Intensity);
        Assert.Equal(LightType.Point, light.LightType);

        var cloneChild = clone.Children.Single();
        Assert.Equal("Child", cloneChild.Name);
        Assert.NotEqual(child.EntityGuid, cloneChild.EntityGuid);
        Assert.Equal(45f, cloneChild.GetComponent<CameraComponent>()!.FieldOfViewDegrees);
    }

    [Fact]
    public void Instantiate_WithoutReassign_KeepsDocumentGuids()
    {
        var source = new GameEntity("Solo");
        source.Components.Add(new Transform());
        var documents = PrimalEditor_Avalonia.GameProject.Serializer.ToEntityDocuments(new[] { source });

        var roots = PrimalEditor_Avalonia.GameProject.Serializer.InstantiateEntityDocuments(
            documents, reassignGuids: false);

        Assert.Equal(source.EntityGuid, roots.Single().EntityGuid);
    }

    [Fact]
    public void Instantiate_PreservesSoftBodyFieldsIncludingFallbackPolicy()
    {
        // A03 lite: SoftBody survives prefab EntityDocument → Instantiate without live Player.
        var source = new GameEntity("ClothPrefab");
        source.Components.Add(new Transform());
        var soft = SoftBodyComponent.FromPreset("catch_net");
        soft.FallbackPolicy = 2;
        soft.WindWorldMpsZ = 1.5f;
        source.Components.Add(soft);

        var documents = Serializer.ToEntityDocuments(new[] { source });
        var clone = Serializer.InstantiateEntityDocuments(documents, reassignGuids: true).Single();
        Assert.NotEqual(source.EntityGuid, clone.EntityGuid);

        var restored = clone.GetComponent<SoftBodyComponent>();
        Assert.NotNull(restored);
        Assert.Equal("catch_net", restored!.Preset);
        Assert.Equal(2u, restored.FallbackPolicy);
        Assert.Equal(1.5f, restored.WindWorldMpsZ);
        Assert.Equal(soft.Nx, restored.Nx);
        Assert.Equal(soft.Ny, restored.Ny);
        Assert.True(restored.TryValidateTopology(out _), "prefab SoftBody topology must stay valid");
    }
}
