using System;
using System.Runtime.InteropServices;
using PrimalEditor_Avalonia.Components;

namespace PrimalEditor_Avalonia.Native;

/// <summary>
/// SB3 SoftBody ABI V1 mirrors — sizes/offsets locked against
/// Engine/Simulation/SoftBodyAbiV1.h and EngineDLL PhysicsSoft* exports.
/// Units: meters, seconds; right-handed Y-up.
/// </summary>
public static class SoftBodyNative
{
    public const uint DescVersion = 1;
    public const uint ClothGridVersion = 1;

    /// <summary>
    /// Test seam: when set, materialize/remove/release skip DllImport and use the hook.
    /// SoftBody rematerialize unit tests set this; production leaves null.
    /// </summary>
    public static Func<SoftBodyComponent, float, float, float, uint, (ulong softId, ulong assetId)?>? MaterializeHook { get; set; }
    public static Func<ulong, bool>? RemoveHook { get; set; }
    public static Func<ulong, bool>? ReleaseAssetHook { get; set; }
    public static Func<uint, bool>? RemoveEntityHook { get; set; }

    /// <summary>True when a materialize test hook is installed (bypass live PhysicsIsInitialized).</summary>
    public static bool HasMaterializeHook => MaterializeHook != null;

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct SoftBodyCapsV1
    {
        public uint AbiVersion;
        public uint FormatVersion;
        public uint Backend;
        public uint Modes;
        public uint ContactSupport;
        public uint MaxInstances;
        public uint MaxVertices;
        public uint MaxConstraints;
        public uint Flags;
        public uint Reserved;

        public static void AssertSize()
        {
            var n = Marshal.SizeOf<SoftBodyCapsV1>();
            if (n != 40)
                throw new InvalidOperationException($"SoftBodyCapsV1 size {n} != 40");
        }
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct SoftBodyStateV1
    {
        public ulong SoftId;
        public ulong ResetEpoch;
        public ulong CompletedStep;
        public uint VertexCount;
        public uint TriangleCount;
        public float AabbMinX, AabbMinY, AabbMinZ;
        public float AabbMaxX, AabbMaxY, AabbMaxZ;
        public uint Flags;
        public uint Reserved;

        public static void AssertSize()
        {
            var n = Marshal.SizeOf<SoftBodyStateV1>();
            if (n != 64)
                throw new InvalidOperationException($"SoftBodyStateV1 size {n} != 64");
        }
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct SoftBodyDescV1
    {
        public uint Size;
        public uint Version;
        public ulong Asset;
        public uint Mode;
        public uint Flags;
        public float PositionX, PositionY, PositionZ;
        public float RotationX, RotationY, RotationZ, RotationW;
        public float DampingPerS;
        public float Friction;
        public float VertexRadiusM;
        public float GravityFactor;
        public uint Iterations;

        public static void AssertSize()
        {
            var n = Marshal.SizeOf<SoftBodyDescV1>();
            if (n != 72)
                throw new InvalidOperationException($"SoftBodyDescV1 size {n} != 72");
            // FieldOffset probes via Marshal.OffsetOf
            if (Marshal.OffsetOf<SoftBodyDescV1>(nameof(Asset)).ToInt32() != 8)
                throw new InvalidOperationException("SoftBodyDescV1.Asset offset != 8");
            if (Marshal.OffsetOf<SoftBodyDescV1>(nameof(Iterations)).ToInt32() != 68)
                throw new InvalidOperationException("SoftBodyDescV1.Iterations offset != 68");
        }

        public static SoftBodyDescV1 CreateDefault(ulong asset)
        {
            return new SoftBodyDescV1
            {
                Size = 72,
                Version = DescVersion,
                Asset = asset,
                Mode = 1, // cloth
                Flags = 0,
                PositionX = 0, PositionY = 0, PositionZ = 0,
                RotationX = 0, RotationY = 0, RotationZ = 0, RotationW = 1,
                DampingPerS = 0.1f,
                Friction = 0.2f,
                VertexRadiusM = 0.005f,
                GravityFactor = 1f,
                Iterations = 5,
            };
        }
    }

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    public struct SoftBodyClothGridV1
    {
        public uint Size;
        public uint Version;
        public uint Nx;
        public uint Ny;
        public float WidthM;
        public float HeightM;
        public float AreaDensityKgM2;
        public uint RestPlane;
        public float OriginX, OriginY, OriginZ;
        public float UniformScale;
        public uint FixFlags;
        public uint Reserved;

        public static void AssertSize()
        {
            var n = Marshal.SizeOf<SoftBodyClothGridV1>();
            if (n != 56)
                throw new InvalidOperationException($"SoftBodyClothGridV1 size {n} != 56");
        }
    }

    static SoftBodyNative()
    {
        SoftBodyCapsV1.AssertSize();
        SoftBodyStateV1.AssertSize();
        SoftBodyDescV1.AssertSize();
        SoftBodyClothGridV1.AssertSize();
    }

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftGetCapsV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftGetCapsV1(ref SoftBodyCapsV1 outCaps);

    /// <summary>
    /// Query soft-body caps without a physics world. Returns null if native is
    /// unloaded or the export is missing (older DLL → unavailable).
    /// </summary>
    public static SoftBodyCapsV1? TryGetCaps()
    {
        if (!NativeEngineBridge.IsLoaded) return null;
        try
        {
            var caps = new SoftBodyCapsV1();
            return _PhysicsSoftGetCapsV1(ref caps) != 0 ? caps : null;
        }
        catch (EntryPointNotFoundException) { return null; }
        catch (DllNotFoundException) { return null; }
    }

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftLoadClothGridV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftLoadClothGridV1(ref SoftBodyClothGridV1 cook, out ulong outAsset);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftReleaseAssetV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftReleaseAssetV1(ulong asset);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftCreateV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftCreateV1(ref SoftBodyDescV1 desc, out ulong outHandle);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftGetStateV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftGetStateV1(ulong softId, ref SoftBodyStateV1 outState);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftCopyPositionsV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftCopyPositionsV1(ulong softId, float[]? xyzWorldM,
        uint capacityVertices, out uint requiredVertices);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftRemoveV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftRemoveV1(ulong softId);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftResetV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftResetV1(ulong softId);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftSetWindWorldMpsV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _PhysicsSoftSetWindWorldMpsV1(ulong softId, float[] windXyz);

    [DllImport("PrimalEngine", EntryPoint = "AddEntitySoftBodyV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _AddEntitySoftBodyV1(uint entityId, ulong softId, ulong assetId, uint mode);

    [DllImport("PrimalEngine", EntryPoint = "RemoveEntitySoftBodyV1", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint _RemoveEntitySoftBodyV1(uint entityId);

    public static bool TryLoadClothGrid(ref SoftBodyClothGridV1 cook, out ulong asset)
    {
        asset = 0;
        if (!NativeEngineBridge.IsLoaded) return false;
        try { return _PhysicsSoftLoadClothGridV1(ref cook, out asset) != 0 && asset != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TryReleaseAsset(ulong asset)
    {
        if (asset == 0) return false;
        if (ReleaseAssetHook != null) return ReleaseAssetHook(asset);
        if (!NativeEngineBridge.IsLoaded) return false;
        try { return _PhysicsSoftReleaseAssetV1(asset) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TryCreate(ref SoftBodyDescV1 desc, out ulong softId)
    {
        softId = 0;
        if (!NativeEngineBridge.IsLoaded) return false;
        try { return _PhysicsSoftCreateV1(ref desc, out softId) != 0 && softId != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TryRemove(ulong softId)
    {
        if (softId == 0) return false;
        if (RemoveHook != null) return RemoveHook(softId);
        if (!NativeEngineBridge.IsLoaded) return false;
        try { return _PhysicsSoftRemoveV1(softId) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TryReset(ulong softId)
    {
        if (!NativeEngineBridge.IsLoaded || softId == 0) return false;
        try { return _PhysicsSoftResetV1(softId) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TrySetWind(ulong softId, float x, float y, float z)
    {
        if (!NativeEngineBridge.IsLoaded || softId == 0) return false;
        try { return _PhysicsSoftSetWindWorldMpsV1(softId, new[] { x, y, z }) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    public static bool TryGetState(ulong softId, out SoftBodyStateV1 state)
    {
        state = default;
        if (!NativeEngineBridge.IsLoaded || softId == 0) return false;
        try
        {
            return _PhysicsSoftGetStateV1(softId, ref state) != 0;
        }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    /// <summary>
    /// Bind an existing soft instance to a native entity (single entity path).
    /// </summary>
    public static bool TryAddEntitySoftBody(uint entityId, ulong softId, ulong assetId, uint mode)
    {
        if (!NativeEngineBridge.IsLoaded || softId == 0 ||
            entityId == 0 || entityId == NativeEngineBridge.InvalidEntityId)
            return false;
        try { return _AddEntitySoftBodyV1(entityId, softId, assetId, mode) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    /// <summary>
    /// Remove SoftBody ECS component; also destroys the soft instance.
    /// </summary>
    public static bool TryRemoveEntitySoftBody(uint entityId)
    {
        if (entityId == 0 || entityId == NativeEngineBridge.InvalidEntityId)
            return false;
        if (RemoveEntityHook != null) return RemoveEntityHook(entityId);
        if (!NativeEngineBridge.IsLoaded) return false;
        try { return _RemoveEntitySoftBodyV1(entityId) != 0; }
        catch (EntryPointNotFoundException) { return false; }
        catch (DllNotFoundException) { return false; }
    }

    /// <summary>
    /// Cook grid from SoftBodyComponent + Create at transform position.
    /// When <paramref name="entityId"/> is valid, also binds via AddEntitySoftBodyV1
    /// (editor/Player entity path). Requires physics world already initialized.
    /// </summary>
    public static bool TryMaterializeFromComponent(
        SoftBodyComponent soft,
        float posX, float posY, float posZ,
        out ulong softId,
        out ulong assetId,
        uint entityId = 0)
    {
        softId = 0;
        assetId = 0;
        if (!soft.IsEnabled) return false;
        if (!soft.TryValidateTopology(out _)) return false;

        if (MaterializeHook != null)
        {
            var hooked = MaterializeHook(soft, posX, posY, posZ, entityId);
            if (hooked is null) return false;
            softId = hooked.Value.softId;
            assetId = hooked.Value.assetId;
            return softId != 0;
        }

        var grid = new SoftBodyClothGridV1
        {
            Size = 56,
            Version = ClothGridVersion,
            Nx = soft.Nx,
            Ny = soft.Ny,
            WidthM = soft.WidthM,
            HeightM = soft.HeightM,
            AreaDensityKgM2 = soft.AreaDensityKgM2,
            RestPlane = soft.RestPlane,
            OriginX = 0f,
            OriginY = 0f,
            OriginZ = 0f,
            UniformScale = 1f,
            FixFlags = soft.FixFlags,
            Reserved = 0,
        };
        if (!TryLoadClothGrid(ref grid, out assetId)) return false;

        var desc = SoftBodyDescV1.CreateDefault(assetId);
        desc.Mode = soft.Mode == 0 ? 1u : soft.Mode;
        desc.PositionX = posX;
        desc.PositionY = posY;
        desc.PositionZ = posZ;
        desc.DampingPerS = soft.DampingPerS;
        desc.Friction = soft.Friction;
        desc.VertexRadiusM = soft.VertexRadiusM;
        desc.GravityFactor = soft.GravityFactor;
        desc.Iterations = soft.Iterations == 0 ? 5u : soft.Iterations;

        if (!TryCreate(ref desc, out softId))
        {
            TryReleaseAsset(assetId);
            assetId = 0;
            return false;
        }

        if (entityId != 0 && entityId != NativeEngineBridge.InvalidEntityId)
        {
            if (!TryAddEntitySoftBody(entityId, softId, assetId, desc.Mode))
            {
                TryRemove(softId);
                TryReleaseAsset(assetId);
                softId = 0;
                assetId = 0;
                return false;
            }
        }

        TrySetWind(softId, soft.WindWorldMpsX, soft.WindWorldMpsY, soft.WindWorldMpsZ);
        return true;
    }
}
