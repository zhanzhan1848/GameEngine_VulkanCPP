using System;
using System.Linq;
using System.Text.Json;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.GameProject;
using PrimalEditor_Avalonia.GameProject.Documents;
using PrimalEditor_Avalonia.Tests.TestInfrastructure;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Components;

/// <summary>
/// character-animation S1（T1.3）：AnimationPlayerComponent 的场景保存/加载
/// 字段保真 + discriminator 稳定 id（照 CameraSerializationTests 模式）。
/// </summary>
public sealed class AnimationPlayerSerializerTests
{
    [Fact]
    public void Scene_RoundTripsAnimationPlayerFields()
    {
        using var temp = new TemporaryProject();
        var scene = new Scene("Anim");
        var entity = new GameEntity("Hero");
        entity.Components.Add(new AnimationPlayerComponent
        {
            SkeletonPath = "Content/Characters/hero.skel",
            ClipPath = "Content/Characters/hero.anims",
            ClipIndex = 2,
            Speed = 1.5f,
            Playing = false,
            Loop = false,
            StartTime = 0.25f,
        });
        scene.Entities.Add(entity);
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var restored = Serializer.LoadScene(path)!.Entities.Single().GetComponent<AnimationPlayerComponent>();

        Assert.NotNull(restored);
        Assert.Equal("Content/Characters/hero.skel", restored!.SkeletonPath);
        Assert.Equal("Content/Characters/hero.anims", restored.ClipPath);
        Assert.Equal(2, restored.ClipIndex);
        Assert.Equal(1.5f, restored.Speed);
        Assert.False(restored.Playing);
        Assert.False(restored.Loop);
        Assert.Equal(0.25f, restored.StartTime);
        Assert.True(restored.IsEnabled);
    }

    [Fact]
    public void Scene_RoundTripsAnimationPlayerDefaults()
    {
        // 默认值保真：ClipIndex=0 / Speed=1 / Playing=true / Loop=true / StartTime=0 / 空路径。
        using var temp = new TemporaryProject();
        var scene = new Scene("AnimDefaults");
        scene.Entities.Add(new GameEntity("Idle") { Components = { new AnimationPlayerComponent() } });
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var restored = Serializer.LoadScene(path)!.Entities.Single().GetComponent<AnimationPlayerComponent>();

        Assert.NotNull(restored);
        Assert.Equal(string.Empty, restored!.SkeletonPath);
        Assert.Equal(string.Empty, restored.ClipPath);
        Assert.Equal(0, restored.ClipIndex);
        Assert.Equal(1f, restored.Speed);
        Assert.True(restored.Playing);
        Assert.True(restored.Loop);
        Assert.Equal(0f, restored.StartTime);
    }

    [Fact]
    public void SceneDocument_WritesStableAnimationPlayerDiscriminator()
    {
        // 写侧稳定 id："animationplayer"（读侧 switch 同键——往返测试已覆盖）。
        var entity = new GameEntity("Hero");
        entity.Components.Add(new AnimationPlayerComponent());
        var scene = new Scene("Discriminator") { Entities = { entity } };

        var json = JsonSerializer.Serialize(Serializer.ToSceneDocument(scene), SceneDocument.JsonOptions);
        var parsed = JsonDocument.Parse(json);

        var component = parsed.RootElement.GetProperty("Entities")[0].GetProperty("Components")[0];
        Assert.Equal("animationplayer", component.GetProperty("$type").GetString());
    }

    [Fact]
    public void Scene_RoundTripsAnimationPlayerAlongsideCollider()
    {
        // 与 collider/rigidBody 同实体共存：各组件独立往返，互不串扰。
        using var temp = new TemporaryProject();
        var scene = new Scene("Mixed");
        var entity = new GameEntity("RiggedProp");
        entity.Components.Add(new ColliderComponent { Shape = ColliderShape.Sphere, HalfX = 0.25f, HalfY = 0.25f, HalfZ = 0.25f });
        entity.Components.Add(new AnimationPlayerComponent { SkeletonPath = "Content/x.skel", ClipPath = "Content/x.anims", ClipIndex = 1, Speed = 2f });
        scene.Entities.Add(entity);
        var path = System.IO.Path.Combine(temp.ScenesPath, scene.Guid.Value + ".scene");

        Serializer.SaveScene(scene, path);
        var restoredEntity = Serializer.LoadScene(path)!.Entities.Single();

        var collider = restoredEntity.GetComponent<ColliderComponent>();
        var animation = restoredEntity.GetComponent<AnimationPlayerComponent>();
        Assert.NotNull(collider);
        Assert.NotNull(animation);
        Assert.Equal(ColliderShape.Sphere, collider!.Shape);
        Assert.Equal(0.25f, collider.HalfX);
        Assert.Equal("Content/x.skel", animation!.SkeletonPath);
        Assert.Equal("Content/x.anims", animation.ClipPath);
        Assert.Equal(1, animation.ClipIndex);
        Assert.Equal(2f, animation.Speed);
    }
}
