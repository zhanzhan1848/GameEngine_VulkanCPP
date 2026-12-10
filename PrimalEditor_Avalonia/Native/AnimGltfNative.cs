using System;
using System.Runtime.InteropServices;
using System.Text;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Native;

/// <summary>
/// character-animation S3-T3.3 / S4-B4.1：EngineDLL/AnimationAPI 烘焙 glTF 导出与重导入对账 P/Invoke。
/// 调用方须先检查 <see cref="Available"/>；报告为 JSON（字段契约见 Engine/Animation/AnimGltf.h）。
/// </summary>
public static class AnimGltfNative
{
    private const int ReportCapacity = 64 * 1024;

    public static bool Available => NativeEngineBridge.IsLoaded;

    [DllImport("PrimalEngine", EntryPoint = "AnimExportBakedGltfEx", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint AnimExportBakedGltfExNative(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string skeletonPath,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string animsPath,
        uint clipIndex,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string? layersPath,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string? rigPath,
        float fps,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string outGltfPath,
        byte[] reportJson,
        uint reportCapacity);

    [DllImport("PrimalEngine", EntryPoint = "AnimReimportCheck", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint AnimReimportCheckNative(
        [MarshalAs(UnmanagedType.LPUTF8Str)] string skeletonPath,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string? layersPath,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string gltfPath,
        byte[] reportJson,
        uint reportCapacity);

    /// <summary>
    /// 烘焙导出（含内存自检）。rigPath 为空 = 无 IK 求解器（含 kind=ik 层的文档将被引擎拒绝）。
    /// 返回 true = 成功且自检通过（此时才会落盘）。
    /// </summary>
    public static bool ExportBakedGltf(string skeletonPath, string animsPath, uint clipIndex,
        string? layersPath, string? rigPath, float fps, string outGltfPath, out string reportJson)
    {
        var buffer = new byte[ReportCapacity];
        var ok = AnimExportBakedGltfExNative(skeletonPath, animsPath, clipIndex, layersPath, rigPath, fps,
            outGltfPath, buffer, (uint)buffer.Length) == 1u;
        reportJson = ReadReport(buffer);
        return ok;
    }

    /// <summary>重导入对账（只读）。返回 true = 无缺失节点、无图层修复项且结构可解析。</summary>
    public static bool ReimportCheck(string skeletonPath, string? layersPath, string gltfPath, out string reportJson)
    {
        var buffer = new byte[ReportCapacity];
        var ok = AnimReimportCheckNative(skeletonPath, layersPath, gltfPath, buffer, (uint)buffer.Length) == 1u;
        reportJson = ReadReport(buffer);
        return ok;
    }

    private static string ReadReport(byte[] buffer)
    {
        var n = Array.IndexOf(buffer, (byte)0);
        return Encoding.UTF8.GetString(buffer, 0, n < 0 ? buffer.Length : n);
    }
}
