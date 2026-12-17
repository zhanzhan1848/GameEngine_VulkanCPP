using System;
using System.Linq;
using System.Text.Json;
using PrimalEditor_Avalonia.GameProject.Documents;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.ViewModels;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Components;

public sealed class LightSerializationTests
{
    [Fact]
    public void Scene_RoundTripsLightParameters()
    {
        using var temp = new TemporaryProject();
        var scene = new Scene("Main");
        var entity = new GameEntity("Sun");
        entity.Components.Add(new LightComponent
        {
            LightType = LightType.Directional,
            ColorR = 1f,
            ColorG = .95f,
            ColorB = .85f,
            Intensity = 4f,
            Range = 25f,
            UmbraAngle = .2f,
            PenumbraAngle = .4f,
            CastShadow = true,
            IsEnabled = false
        });
        scene.Entities.Add(entity);
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var light = Serializer.LoadScene(path)!.Entities.Single().GetComponent<LightComponent>();

        Assert.NotNull(light);
        Assert.Equal(LightType.Directional, light!.LightType);
        Assert.Equal(4f, light.Intensity);
        Assert.True(light.CastShadow);
        Assert.False(light.IsEnabled);
        Assert.True(light.Photometric);
        Assert.Equal(.2f, light.UmbraAngle);
        Assert.Equal(.4f, light.PenumbraAngle);
    }

    [Fact]
    public void LegacyRadiansAndArtisticIntensitySurviveResave()
    {
        const string old = """{"LightType":2,"UmbraAngle":0.34906585,"PenumbraAngle":0.5235988,"CastShadow":false}""";
        var light = JsonSerializer.Deserialize<LightComponent>(old, SceneDocument.JsonOptions)!;
        Assert.Equal(20f, light.InnerHalfAngleDegrees, 4);
        Assert.Equal(30f, light.OuterHalfAngleDegrees, 4);
        var saved = JsonSerializer.Serialize(light, SceneDocument.JsonOptions);
        var reloaded = JsonSerializer.Deserialize<LightComponent>(saved, SceneDocument.JsonOptions)!;
        Assert.False(reloaded.Photometric);
        Assert.False(reloaded.CastShadow);
        Assert.Equal(light.UmbraAngle, reloaded.UmbraAngle);
    }

    [Fact]
    public void InspectorUndoRestoresOriginalSpotAfterSelectionChanges()
    {
        var undo = new UndoRedo();
        var vm = new PropertiesViewModel { UndoRedoQuery = () => undo };
        var a = new GameEntity("A");
        var b = new GameEntity("B");
        var spot = new LightComponent { LightType = LightType.Spot };
        a.Components.Add(spot);
        b.Components.Add(new LightComponent());
        vm.Entities = new[] { a };
        vm.Light!.InnerHalfAngleDegrees = 10f;
        vm.Light.CastShadow = false;
        vm.Entities = new[] { b };
        undo.Undo();
        undo.Undo();
        Assert.True(spot.CastShadow);
        Assert.Equal(20f, spot.InnerHalfAngleDegrees, 4);
        undo.Redo();
        undo.Redo();
        Assert.False(spot.CastShadow);
        Assert.Equal(10f, spot.InnerHalfAngleDegrees, 4);
        Assert.True(b.GetComponent<LightComponent>()!.CastShadow);
    }

    [Fact]
    public void RectanglePersistsDimensionsSidednessAndFluxUnit()
    {
        var source = new LightComponent { LightType = LightType.Rectangle, Intensity = 600f,
            WidthMeters = 2.5f, HeightMeters = 1.2f, TwoSided = true, LuminanceNits = true, UseEntityMeshAsEmitter = true };
        var saved = JsonSerializer.Serialize(source, SceneDocument.JsonOptions);
        var light = JsonSerializer.Deserialize<LightComponent>(saved, SceneDocument.JsonOptions)!;
        Assert.Equal(LightType.Rectangle, light.LightType);
        Assert.Equal(2.5f, light.WidthMeters);
        Assert.Equal(1.2f, light.HeightMeters);
        Assert.True(light.UseEntityMeshAsEmitter && light.TwoSided && light.LuminanceNits && light.Photometric);
        Assert.Throws<ArgumentOutOfRangeException>(() => light.HeightMeters = 0);
    }

    [Fact]
    public void Light_RejectsInvalidParameters()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => new LightComponent { Intensity = -1 });
        Assert.Throws<ArgumentOutOfRangeException>(() => new LightComponent { Range = -1 });
    }
}
