using System;
using System.Collections.Generic;
using PrimalEditor_Avalonia.Components;
using PrimalEditor_Avalonia.Content;
using PrimalEditor_Avalonia.GameProject.Identifiers;
using PrimalEditor_Avalonia.Native;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Native;

/// <summary>SB3 A02 — ConfigVersion rematerialize keeps one soft instance per entity.</summary>
public sealed class SoftBodyRematerializeTests : IDisposable
{
    private ulong _nextSoft = 100;
    private ulong _nextAsset = 1000;
    private readonly List<ulong> _created = new();
    private readonly List<ulong> _removed = new();

    public SoftBodyRematerializeTests()
    {
        SoftBodyNative.MaterializeHook = (soft, _, _, _, _) =>
        {
            var softId = _nextSoft++;
            var assetId = _nextAsset++;
            _created.Add(softId);
            return (softId, assetId);
        };
        SoftBodyNative.RemoveHook = id =>
        {
            _removed.Add(id);
            return true;
        };
        SoftBodyNative.ReleaseAssetHook = _ => true;
        SoftBodyNative.RemoveEntityHook = _ => false;
    }

    public void Dispose()
    {
        SoftBodyNative.MaterializeHook = null;
        SoftBodyNative.RemoveHook = null;
        SoftBodyNative.ReleaseAssetHook = null;
        SoftBodyNative.RemoveEntityHook = null;
    }

    [Fact]
    public void RematerializeStale_SameGuidKeepsSingleInstance()
    {
        var bridge = new SoftBridge();
        var sync = new SceneRuntimeSynchronizer(bridge, new(), new(), new());
        var entity = new GameEntity("Cloth");
        entity.Components.Add(new Transform());
        entity.Components.Add(SoftBodyComponent.FromPreset("hanging_sheet"));
        sync.SyncEntity(entity);

        var soft = entity.GetComponent<SoftBodyComponent>()!;
        // SyncEntity already materializes SoftBody when the hook is installed.
        if (sync.SoftInstanceCount == 0)
            Assert.Equal(1, sync.MaterializeSoftBodies());
        Assert.Equal(1, sync.SoftInstanceCount);
        Assert.True(sync.TryGetSoftHandle(entity.EntityGuid.Value, out var softId1));
        Assert.True(sync.TryGetSoftConfigVersion(entity.EntityGuid.Value, out var applied1));
        Assert.Equal(soft.ConfigVersion, applied1);

        Assert.Equal(0, sync.MaterializeSoftBodies());
        Assert.Equal(1, sync.SoftInstanceCount);

        soft.DampingPerS = 0.55f;
        soft.ConfigVersion++;
        var (removed, created, count) = sync.RematerializeStaleSoftBodies();
        Assert.Equal(1, removed);
        Assert.Equal(1, created);
        Assert.Equal(1, count);
        Assert.Equal(1, sync.SoftInstanceCount);
        Assert.True(sync.TryGetSoftHandle(entity.EntityGuid.Value, out var softId2));
        Assert.NotEqual(softId1, softId2);
        Assert.True(sync.TryGetSoftConfigVersion(entity.EntityGuid.Value, out var applied2));
        Assert.Equal(soft.ConfigVersion, applied2);
        Assert.Equal(2, _created.Count);
        Assert.Single(_removed);
        Assert.Equal(softId1, _removed[0]);
    }

    [Fact]
    public void TwoSoftBodies_RematerializeOne_LeavesOtherHandleIntact()
    {
        var bridge = new SoftBridge();
        var sync = new SceneRuntimeSynchronizer(bridge, new(), new(), new());
        var a = new GameEntity("ClothA");
        a.Components.Add(new Transform());
        a.Components.Add(SoftBodyComponent.FromPreset("hanging_sheet"));
        var b = new GameEntity("ClothB");
        b.Components.Add(new Transform());
        b.Components.Add(SoftBodyComponent.FromPreset("catch_net"));
        sync.SyncEntity(a);
        sync.SyncEntity(b);
        if (sync.SoftInstanceCount < 2)
            sync.MaterializeSoftBodies();
        Assert.Equal(2, sync.SoftInstanceCount);
        Assert.True(sync.TryGetSoftHandle(a.EntityGuid.Value, out var softA1));
        Assert.True(sync.TryGetSoftHandle(b.EntityGuid.Value, out var softB1));
        Assert.NotEqual(softA1, softB1);

        var softA = a.GetComponent<SoftBodyComponent>()!;
        softA.DampingPerS = 0.7f;
        softA.ConfigVersion++;
        var (removed, created, count) = sync.RematerializeStaleSoftBodies();
        Assert.Equal(1, removed);
        Assert.Equal(1, created);
        Assert.Equal(2, count);
        Assert.Equal(2, sync.SoftInstanceCount);
        Assert.True(sync.TryGetSoftHandle(a.EntityGuid.Value, out var softA2));
        Assert.True(sync.TryGetSoftHandle(b.EntityGuid.Value, out var softB2));
        Assert.NotEqual(softA1, softA2);
        Assert.Equal(softB1, softB2);
    }

    /// <summary>Minimal bridge stub — only SoftBody rematerialize path is exercised.</summary>
    private sealed class SoftBridge : INativeEngineBridgeLike
    {
        public bool IsLoaded => true;
        public uint CreateEntity(float x, float y, float z) => 1;
        public void DestroyEntity(uint entityId) { }
        public void SetEntityTransform(uint entityId, float[] position, float[] rotation, float[] scale) { }
        public uint AddEntityLight(uint entityId, LightComponent light) => entityId;
        public uint AddEntityCamera(uint entityId, uint projectionType, float fieldOfView, float aspectRatio, float nearZ, float farZ, float[] upVector) => entityId;
        public uint AddEntityCollider(uint entityId, uint shape, float[] halfExtents, float[] offset, bool isTrigger, uint layer) => 1;
        public uint RemoveEntityCollider(uint entityId) => 1;
        public uint AddEntityRigidBody(uint entityId, uint mode, float mass, float restitution, float friction, float[] velocity) => 1;
        public uint RemoveEntityRigidBody(uint entityId) => 1;
        public bool EntityHasCollider(uint entityId) => false;
        public bool EntityHasRigidBody(uint entityId) => false;
        public bool AddEntityAnimation(uint entityId, AnimationPlayerComponent player, string skeletonPath, string clipPath) => false;
        public bool ParticleEnsureSystems() => false;
        public uint ParticleEmitterConfigSize() => 0;
        public uint EmitterCreateForEntity(uint entityId, byte[] config) => 0;
        public bool EmitterRemoveFromEntity(uint entityId) => false;
        public bool EmitterSetSpawnRate(uint entityId, float rate) => false;
        public string? ParticlePresetList() => null;
        public bool ParticlePresetApplyToConfig(string name, byte[] config) => false;
        public bool SetEntityMaterialGraph(uint entityId, string json) => false;
        public void ClearEntityMaterialGraph(uint entityId) { }
        public void ProceduralMeshDestroy(ulong contentId) { }
        public uint? TryGetRenderMeshEntityId(uint entityId) => null;
        public ulong ImportMesh(string cookedPath) => 0;
        public uint CreateMaterial(AssetGuid shaderGuid) => 0;
        public void SetEntityMesh(uint entityId, ulong geometryContentId, uint[] materialRuntimeIds, uint materialCount) { }
        public void UnbindEntityMesh(uint entityId) { }
        public ulong CreateDefaultMaterial() => 0;
        public ulong ProceduralMeshCreate(uint meshType, float[] parameters) => 0;
        public void ApplyMaterialGraph(uint entityId, uint graphId) { }
    }
}
