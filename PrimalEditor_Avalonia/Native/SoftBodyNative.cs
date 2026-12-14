using System;
using System.Runtime.InteropServices;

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
    public static extern uint PhysicsSoftLoadClothGridV1(ref SoftBodyClothGridV1 cook, out ulong outAsset);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftReleaseAssetV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftReleaseAssetV1(ulong asset);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftCreateV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftCreateV1(ref SoftBodyDescV1 desc, out ulong outHandle);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftGetStateV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftGetStateV1(ulong softId, ref SoftBodyStateV1 outState);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftCopyPositionsV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftCopyPositionsV1(ulong softId, float[]? xyzWorldM,
        uint capacityVertices, out uint requiredVertices);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftRemoveV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftRemoveV1(ulong softId);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftResetV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftResetV1(ulong softId);

    [DllImport("PrimalEngine", EntryPoint = "PhysicsSoftSetWindWorldMpsV1", CallingConvention = CallingConvention.Cdecl)]
    public static extern uint PhysicsSoftSetWindWorldMpsV1(ulong softId, float[] windXyz);
}
