using System;
using Avalonia;
using Avalonia.Controls;

namespace PrimalEditor_Avalonia.Common;

internal static class EditorWindowPlacement
{
    // Window sizes are in DIPs. Persisted positions and screen work areas use
    // desktop coordinates (points on macOS, device pixels on Windows).
    public static void Fit(Window window, PixelPoint? savedPosition = null, bool fillWorkArea = false)
    {
        var screen = window.Screens.ScreenFromPoint(savedPosition ?? window.Position)
                     ?? window.Screens.Primary;
        if (screen == null || screen.WorkingArea.Width <= 0 || screen.WorkingArea.Height <= 0) return;

        var scale = OperatingSystem.IsMacOS() ? 1 : screen.Scaling;
        var area = screen.WorkingArea;
        var available = area.Size.ToSize(scale);
        // Leave room for native window borders and the title bar before Show().
        var maxWidth = Math.Max(1, available.Width - 16);
        var maxHeight = Math.Max(1, available.Height - 40);
        window.MinWidth = Math.Min(window.MinWidth, maxWidth);
        window.MinHeight = Math.Min(window.MinHeight, maxHeight);
        window.Width = Math.Clamp(fillWorkArea ? available.Width * 0.94 : window.Width,
                                  window.MinWidth, maxWidth);
        window.Height = Math.Clamp(fillWorkArea ? available.Height * 0.92 : window.Height,
                                   window.MinHeight, maxHeight);

        if (savedPosition is { } saved && area.Contains(saved))
        {
            var width = (int)Math.Ceiling((window.Width + 16) * scale);
            var height = (int)Math.Ceiling((window.Height + 40) * scale);
            window.WindowStartupLocation = WindowStartupLocation.Manual;
            window.Position = new PixelPoint(
                Math.Clamp(saved.X, area.X, Math.Max(area.X, area.Right - width)),
                Math.Clamp(saved.Y, area.Y, Math.Max(area.Y, area.Bottom - height)));
        }
        else
        {
            window.WindowStartupLocation = WindowStartupLocation.CenterScreen;
            window.Position = area.Center;
        }
    }
}
