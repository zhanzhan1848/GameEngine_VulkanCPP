using System;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.ViewModels;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.ViewModels;

/// <summary>SB3 A02 — SoftBody inspector multi-select VM + ConfigVersion bump.</summary>
public sealed class PropertiesViewModelSoftBodyTests
{
    private static GameEntity EntityWithSoft(string preset = "hanging_sheet")
    {
        var entity = new GameEntity("Cloth");
        entity.Components.Add(new Transform());
        entity.Components.Add(SoftBodyComponent.FromPreset(preset));
        return entity;
    }

    [Fact]
    public void SoftBodySelection_ExposesInspectorAndWritesBumpConfigVersion()
    {
        var entity = EntityWithSoft();
        var soft = entity.GetComponent<SoftBodyComponent>()!;
        var before = soft.ConfigVersion;

        var properties = new PropertiesViewModel { Entities = new[] { entity } };
        Assert.True(properties.HasSoftBodyComponent);
        Assert.Equal("hanging_sheet", properties.SoftBodyPreset);

        properties.SoftBodyDampingPerS = 0.42f;
        Assert.Equal(0.42f, soft.DampingPerS);
        Assert.Equal(before + 1, soft.ConfigVersion);

        properties.SoftBodyWindZ = 3.5f;
        Assert.Equal(3.5f, soft.WindWorldMpsZ);
        // Wind-only edits must not bump ConfigVersion (CLI parity).
        Assert.Equal(before + 1, soft.ConfigVersion);

        properties.SoftBodyFallbackPolicy = 2;
        Assert.Equal(2u, soft.FallbackPolicy);
        // FallbackPolicy is export/status marker only — no ConfigVersion bump.
        Assert.Equal(before + 1, soft.ConfigVersion);

        properties.SoftBodyPreset = "catch_net";
        Assert.Equal("catch_net", soft.Preset);
        Assert.Equal(1u, soft.RestPlane);
        Assert.True(soft.ConfigVersion > before + 1);
    }

    [Fact]
    public void SoftBody_GetMultiselectionComponent_ReturnsMSSoftBody()
    {
        var entity = EntityWithSoft();
        var ms = new MSEntity();
        ms.SelectedEntities.Add(entity);
        var soft = entity.GetComponent<SoftBodyComponent>()!;
        Assert.IsType<MSSoftBody>(soft.GetMultiselectionComponent(ms));
    }

    [Fact]
    public void DeselectingSoftBody_ClearsInspectorSection()
    {
        var properties = new PropertiesViewModel { Entities = new[] { EntityWithSoft() } };
        Assert.True(properties.HasSoftBodyComponent);
        properties.Entities = Array.Empty<GameEntity>();
        Assert.False(properties.HasSoftBodyComponent);
    }
}
