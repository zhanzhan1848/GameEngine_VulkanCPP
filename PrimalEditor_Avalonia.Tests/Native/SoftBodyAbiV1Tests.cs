using System.Runtime.InteropServices;
using PrimalEditor_Avalonia.Native;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.Native;

/// <summary>SB3 A01 lite — C# SoftBody ABI V1 size/offset locks vs SoftBodyAbiV1.h.</summary>
public class SoftBodyAbiV1Tests
{
    [Fact]
    public void SoftBodyCapsV1_SizeIs40()
    {
        SoftBodyNative.SoftBodyCapsV1.AssertSize();
        Assert.Equal(40, Marshal.SizeOf<SoftBodyNative.SoftBodyCapsV1>());
    }

    [Fact]
    public void SoftBodyStateV1_SizeIs64()
    {
        SoftBodyNative.SoftBodyStateV1.AssertSize();
        Assert.Equal(64, Marshal.SizeOf<SoftBodyNative.SoftBodyStateV1>());
    }

    [Fact]
    public void SoftBodyDescV1_Size72_AndOffsets()
    {
        SoftBodyNative.SoftBodyDescV1.AssertSize();
        Assert.Equal(72, Marshal.SizeOf<SoftBodyNative.SoftBodyDescV1>());
        Assert.Equal(8, Marshal.OffsetOf<SoftBodyNative.SoftBodyDescV1>(nameof(SoftBodyNative.SoftBodyDescV1.Asset)).ToInt32());
        Assert.Equal(68, Marshal.OffsetOf<SoftBodyNative.SoftBodyDescV1>(nameof(SoftBodyNative.SoftBodyDescV1.Iterations)).ToInt32());
    }

    [Fact]
    public void SoftBodyClothGridV1_SizeIs56()
    {
        SoftBodyNative.SoftBodyClothGridV1.AssertSize();
        Assert.Equal(56, Marshal.SizeOf<SoftBodyNative.SoftBodyClothGridV1>());
    }

    [Fact]
    public void SoftBodyDescV1_DistinctFieldPatterns_RoundTripThroughPinnedBytes()
    {
        var a = SoftBodyNative.SoftBodyDescV1.CreateDefault(0xA1B2C3D4E5F60718UL);
        a.Flags = 0x11;
        a.PositionX = 1.25f; a.PositionY = -2.5f; a.PositionZ = 3.75f;
        a.DampingPerS = 0.125f;
        a.Friction = 0.25f;
        a.Iterations = 7;

        var b = SoftBodyNative.SoftBodyDescV1.CreateDefault(0x0102030405060708UL);
        b.Flags = 0x22;
        b.PositionX = -9f; b.PositionY = 8f; b.PositionZ = -7f;
        b.RotationY = 0.70710677f; b.RotationW = 0.70710677f;
        b.DampingPerS = 0.05f;
        b.Friction = 0.4f;
        b.VertexRadiusM = 0.01f;
        b.GravityFactor = 0.5f;
        b.Iterations = 3;

        var bytesA = StructToBytes(a);
        var bytesB = StructToBytes(b);
        Assert.NotEqual(bytesA, bytesB);

        var a2 = BytesToStruct<SoftBodyNative.SoftBodyDescV1>(bytesA);
        Assert.Equal(a.Asset, a2.Asset);
        Assert.Equal(a.Iterations, a2.Iterations);
        Assert.Equal(a.PositionY, a2.PositionY);

        var b2 = BytesToStruct<SoftBodyNative.SoftBodyDescV1>(bytesB);
        Assert.Equal(b.Asset, b2.Asset);
        Assert.Equal(b.Iterations, b2.Iterations);
        Assert.Equal(b.Flags, b2.Flags);
        Assert.NotEqual(a2.Asset, b2.Asset);
    }

    private static byte[] StructToBytes<T>(T value) where T : struct
    {
        var n = Marshal.SizeOf<T>();
        var bytes = new byte[n];
        var handle = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try
        {
            Marshal.StructureToPtr(value, handle.AddrOfPinnedObject(), false);
        }
        finally { handle.Free(); }
        return bytes;
    }

    private static T BytesToStruct<T>(byte[] bytes) where T : struct
    {
        var handle = GCHandle.Alloc(bytes, GCHandleType.Pinned);
        try
        {
            return Marshal.PtrToStructure<T>(handle.AddrOfPinnedObject())!;
        }
        finally { handle.Free(); }
    }
}
