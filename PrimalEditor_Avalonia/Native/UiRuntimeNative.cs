using System;
using System.Runtime.InteropServices;
using System.Text;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Native;

/// <summary>runtime-ui S3：EngineDLL/UiAPI P/Invoke（Designer 预览同源）。</summary>
public static class UiRuntimeNative
{
    public static bool Available => NativeEngineBridge.IsLoaded;

    [DllImport("PrimalEngine", EntryPoint = "UiPlayLoadDocumentJson", CallingConvention = CallingConvention.Cdecl)]
    internal static extern uint PlayLoadDocument([MarshalAs(UnmanagedType.LPUTF8Str)] string json);

    [DllImport("PrimalEngine", EntryPoint = "UiPlayLoadDocumentFile", CallingConvention = CallingConvention.Cdecl)]
    internal static extern uint PlayLoadDocumentFile([MarshalAs(UnmanagedType.LPUTF8Str)] string path);

    [DllImport("PrimalEngine", EntryPoint = "UiPlayUnloadDocument", CallingConvention = CallingConvention.Cdecl)]
    internal static extern void PlayUnloadDocument();

    [DllImport("PrimalEngine", EntryPoint = "UiPlaySetBinding", CallingConvention = CallingConvention.Cdecl)]
    internal static extern void PlaySetBinding([MarshalAs(UnmanagedType.LPUTF8Str)] string path,
        [MarshalAs(UnmanagedType.LPUTF8Str)] string value);

    [DllImport("PrimalEngine", EntryPoint = "UiPlayLayout", CallingConvention = CallingConvention.Cdecl)]
    internal static extern void PlayLayout(uint width, uint height, float scale);

    [DllImport("PrimalEngine", EntryPoint = "UiPlayPushOverlay", CallingConvention = CallingConvention.Cdecl)]
    internal static extern uint PlayPushOverlay();

    [DllImport("PrimalEngine", EntryPoint = "UiPlayProcessPointer", CallingConvention = CallingConvention.Cdecl)]
    internal static extern uint PlayProcessPointer(float x, float y, uint phase, [Out] byte[] clicked, uint capacity);

    [DllImport("PrimalEngine", EntryPoint = "UiLoadDocumentJson", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiLoadDocumentJsonNative([MarshalAs(UnmanagedType.LPUTF8Str)] string utf8Json);

    [DllImport("PrimalEngine", EntryPoint = "UiUnloadDocument", CallingConvention = CallingConvention.Cdecl)]
    private static extern void UiUnloadDocumentNative();

    [DllImport("PrimalEngine", EntryPoint = "UiLayout", CallingConvention = CallingConvention.Cdecl)]
    private static extern void UiLayoutNative(uint widthPx, uint heightPx, float contentScale);

    [DllImport("PrimalEngine", EntryPoint = "UiCopyRasterRgba", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiCopyRasterRgbaNative(IntPtr dst, uint capacity, out uint outW, out uint outH);

    [DllImport("PrimalEngine", EntryPoint = "UiGetNodeRect", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiGetNodeRectNative([MarshalAs(UnmanagedType.LPUTF8Str)] string nodeId,
        out float x, out float y, out float w, out float h);

    [DllImport("PrimalEngine", EntryPoint = "UiHitTest", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiHitTestNative(float x, float y, byte[] dst, uint capacity);

    [DllImport("PrimalEngine", EntryPoint = "UiLoadThemeFile", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiLoadThemeFileNative([MarshalAs(UnmanagedType.LPUTF8Str)] string path);

    [DllImport("PrimalEngine", EntryPoint = "UiClearTheme", CallingConvention = CallingConvention.Cdecl)]
    private static extern void UiClearThemeNative();

    [DllImport("PrimalEngine", EntryPoint = "UiLoadComponentLibraryFile", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiLoadComponentLibraryFileNative([MarshalAs(UnmanagedType.LPUTF8Str)] string path);

    [DllImport("PrimalEngine", EntryPoint = "UiAddImageSearchRoot", CallingConvention = CallingConvention.Cdecl)]
    private static extern uint UiAddImageSearchRootNative([MarshalAs(UnmanagedType.LPUTF8Str)] string path);

    public static bool LoadDocumentJson(string json)
    {
        if (!Available || string.IsNullOrEmpty(json)) return false;
        try { return UiLoadDocumentJsonNative(json) != 0; }
        catch (Exception ex) { Logger.Warning($"UiLoadDocumentJson: {ex.Message}"); return false; }
    }

    public static void UnloadDocument()
    {
        if (!Available) return;
        try { UiUnloadDocumentNative(); } catch { /* ignore */ }
    }

    public static void Layout(int widthPx, int heightPx, float contentScale)
    {
        if (!Available) return;
        try { UiLayoutNative((uint)Math.Max(1, widthPx), (uint)Math.Max(1, heightPx), contentScale); }
        catch (Exception ex) { Logger.Warning($"UiLayout: {ex.Message}"); }
    }

    public static bool TryCopyRaster(byte[] dst, out int width, out int height)
    {
        width = height = 0;
        if (!Available || dst == null || dst.Length == 0) return false;
        try
        {
            var handle = GCHandle.Alloc(dst, GCHandleType.Pinned);
            try
            {
                var ok = UiCopyRasterRgbaNative(handle.AddrOfPinnedObject(), (uint)dst.Length, out var w, out var h) != 0;
                if (!ok) return false;
                width = (int)w;
                height = (int)h;
                return true;
            }
            finally { handle.Free(); }
        }
        catch (Exception ex) { Logger.Warning($"UiCopyRasterRgba: {ex.Message}"); return false; }
    }

    public static bool TryGetNodeRect(string nodeId, out float x, out float y, out float w, out float h)
    {
        x = y = w = h = 0;
        if (!Available || string.IsNullOrEmpty(nodeId)) return false;
        try { return UiGetNodeRectNative(nodeId, out x, out y, out w, out h) != 0; }
        catch { return false; }
    }

    public static string? HitTest(float x, float y)
    {
        if (!Available) return null;
        try
        {
            var buf = new byte[256];
            var n = UiHitTestNative(x, y, buf, (uint)buf.Length);
            if (n == 0) return null;
            return Encoding.UTF8.GetString(buf, 0, (int)n);
        }
        catch { return null; }
    }

    public static bool LoadThemeFile(string path)
    {
        if (!Available || string.IsNullOrEmpty(path)) return false;
        try { return UiLoadThemeFileNative(path) != 0; }
        catch (Exception ex) { Logger.Warning($"UiLoadThemeFile: {ex.Message}"); return false; }
    }

    public static void ClearTheme()
    {
        if (!Available) return;
        try { UiClearThemeNative(); } catch { /* ignore */ }
    }

    public static bool LoadComponentLibraryFile(string path)
    {
        if (!Available || string.IsNullOrEmpty(path)) return false;
        try { return UiLoadComponentLibraryFileNative(path) != 0; }
        catch (Exception ex) { Logger.Warning($"UiLoadComponentLibraryFile: {ex.Message}"); return false; }
    }

    /// <summary>相对 image 路径搜索根（通常为 .pui.json 所在目录）。</summary>
    public static bool AddImageSearchRoot(string path)
    {
        if (!Available || string.IsNullOrEmpty(path)) return false;
        try { return UiAddImageSearchRootNative(path) != 0; }
        catch (Exception ex) { Logger.Warning($"UiAddImageSearchRoot: {ex.Message}"); return false; }
    }
}
