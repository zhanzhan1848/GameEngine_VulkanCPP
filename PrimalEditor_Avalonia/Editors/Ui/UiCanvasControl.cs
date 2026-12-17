using System;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Media;
using Avalonia.Media.Imaging;

namespace PrimalEditor_Avalonia.Editors.Ui;

/// <summary>软件栅格预览 + 选中框；点击命中、拖拽改 offset。</summary>
public sealed class UiCanvasControl : Control
{
    public static readonly StyledProperty<WriteableBitmap?> PreviewProperty =
        AvaloniaProperty.Register<UiCanvasControl, WriteableBitmap?>(nameof(Preview));
    public static readonly StyledProperty<bool> HasSelectionProperty =
        AvaloniaProperty.Register<UiCanvasControl, bool>(nameof(HasSelection));
    public static readonly StyledProperty<float> SelXProperty =
        AvaloniaProperty.Register<UiCanvasControl, float>(nameof(SelX));
    public static readonly StyledProperty<float> SelYProperty =
        AvaloniaProperty.Register<UiCanvasControl, float>(nameof(SelY));
    public static readonly StyledProperty<float> SelWProperty =
        AvaloniaProperty.Register<UiCanvasControl, float>(nameof(SelW));
    public static readonly StyledProperty<float> SelHProperty =
        AvaloniaProperty.Register<UiCanvasControl, float>(nameof(SelH));

    private Point? _dragStart;
    private bool _resizing;

    public WriteableBitmap? Preview
    {
        get => GetValue(PreviewProperty);
        set => SetValue(PreviewProperty, value);
    }
    public bool HasSelection
    {
        get => GetValue(HasSelectionProperty);
        set => SetValue(HasSelectionProperty, value);
    }
    public float SelX { get => GetValue(SelXProperty); set => SetValue(SelXProperty, value); }
    public float SelY { get => GetValue(SelYProperty); set => SetValue(SelYProperty, value); }
    public float SelW { get => GetValue(SelWProperty); set => SetValue(SelWProperty, value); }
    public float SelH { get => GetValue(SelHProperty); set => SetValue(SelHProperty, value); }

    static UiCanvasControl()
    {
        AffectsRender<UiCanvasControl>(PreviewProperty, HasSelectionProperty,
            SelXProperty, SelYProperty, SelWProperty, SelHProperty);
    }

    public UiCanvasControl()
    {
        ClipToBounds = true;
    }

    public override void Render(DrawingContext context)
    {
        base.Render(context);
        var bounds = Bounds;
        context.FillRectangle(Brushes.Black, bounds);
        var bmp = Preview;
        if (bmp != null)
        {
            var dest = new Rect(0, 0, bmp.PixelSize.Width, bmp.PixelSize.Height);
            context.DrawImage(bmp, dest);
        }
        if (HasSelection && SelW > 0 && SelH > 0)
        {
            var r = new Rect(SelX, SelY, SelW, SelH);
            context.DrawRectangle(null, new Pen(Brushes.Gold, 2), r);
            var handle = new Rect(r.Right - 6, r.Bottom - 6, 8, 8);
            context.FillRectangle(Brushes.Gold, handle);
        }
    }

    protected override void OnPointerPressed(PointerPressedEventArgs e)
    {
        base.OnPointerPressed(e);
        if (DataContext is not UiDesignerViewModel vm) return;
        var p = e.GetPosition(this);
        if (HasSelection)
        {
            var handle = new Rect(SelX + SelW - 6, SelY + SelH - 6, 12, 12);
            if (handle.Contains(p))
            {
                _resizing = true;
                _dragStart = p;
                e.Pointer.Capture(this);
                e.Handled = true;
                return;
            }
        }
        vm.SelectAt((float)p.X, (float)p.Y);
        _dragStart = p;
        _resizing = false;
        e.Pointer.Capture(this);
        e.Handled = true;
        InvalidateVisual();
    }

    protected override void OnPointerMoved(PointerEventArgs e)
    {
        base.OnPointerMoved(e);
        if (_dragStart == null || DataContext is not UiDesignerViewModel vm) return;
        if (e.GetCurrentPoint(this).Properties.IsLeftButtonPressed == false) return;
        var p = e.GetPosition(this);
        var dx = (float)(p.X - _dragStart.Value.X);
        var dy = (float)(p.Y - _dragStart.Value.Y);
        if (Math.Abs(dx) < 1 && Math.Abs(dy) < 1) return;
        _dragStart = p;
        if (_resizing) vm.ResizeSelected(dx, dy);
        else vm.NudgeSelectedOffset(dx, dy);
        e.Handled = true;
        InvalidateVisual();
    }

    protected override void OnPointerReleased(PointerReleasedEventArgs e)
    {
        base.OnPointerReleased(e);
        _dragStart = null;
        _resizing = false;
        e.Pointer.Capture(null);
    }
}
