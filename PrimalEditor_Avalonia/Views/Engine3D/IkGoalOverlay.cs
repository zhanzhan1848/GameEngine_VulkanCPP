using System;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Media;

namespace PrimalEditor_Avalonia.Views.Engine3D;

/// <summary>
/// IK 目标 marker 覆盖层（character-animation S2-T2.3e）。在视口世界位置画
/// IK 目标球 + 十字 + 可达状态环，支持拖拽（屏幕位移 → 相机 right/up 平面
/// 世界增量，与 GizmoOverlay 的 dist/focal 约定一致）。
///
/// B03 告警语义：SetGoal 的 ikState 来自 GetEntityLastIkState——
/// 0=reached（绿）/ 1=clamped（黄）/ 2=unreachable（红）/ 其它（灰）。
/// 拖拽经 OnGoalDelta 逐 tick 通知（宿主写播放态目标并重求值），松手
/// OnGoalCommit（宿主提交 AddIkKeyAction 入 undo）。
/// </summary>
public class IkGoalOverlay : Control
{
    public event EventHandler<(float dx, float dy, float dz)>? OnGoalDelta;
    public event EventHandler? OnGoalCommit;

    private (float x, float y, float z) _goal = (0, 0, 0);
    private uint? _ikState;
    public bool IsVisibleInViewport { get; set; }

    public void SetGoal(float x, float y, float z, uint? ikState)
    {
        _goal = (x, y, z);
        _ikState = ikState;
        InvalidateVisual();
    }

    private (float yaw, float pitch, float distance, float targetX, float targetY, float targetZ, float vw, float vh) _camera;
    public void UpdateCamera(float yaw, float pitch, float distance,
        float targetX, float targetY, float targetZ, float vw, float vh)
    {
        _camera = (yaw, pitch, distance, targetX, targetY, targetZ, vw, vh);
        InvalidateVisual();
    }

    private bool _dragging;
    private Point _lastMouse;
    public bool IsDragging => _dragging;

    protected override Size MeasureOverride(Size availableSize) => availableSize;

    private static IBrush StateBrush(uint? state) => state switch
    {
        0 => new SolidColorBrush(Color.FromRgb(0x38, 0xC8, 0x78)),   // reached
        1 => new SolidColorBrush(Color.FromRgb(0xD8, 0xB8, 0x38)),   // clamped
        2 => new SolidColorBrush(Color.FromRgb(0xC8, 0x48, 0x48)),   // unreachable
        _ => new SolidColorBrush(Color.FromRgb(0x90, 0x98, 0xA0)),
    };

    public override void Render(DrawingContext ctx)
    {
        if (!IsVisibleInViewport) return;
        var b = Bounds;
        if (b.Width <= 4 || b.Height <= 4) return;
        var (yaw, pitch, distance, targetX, targetY, targetZ, vw, vh) = _camera;
        float focal = WorldProjector.PerspectiveFocalLength((float)b.Height);
        var basis = ComputeBasis(yaw, pitch, distance, targetX, targetY, targetZ);
        var sp = WorldProjector.Project(
            _goal.x, _goal.y, _goal.z,
            basis.CamX, basis.CamY, basis.CamZ,
            basis.RightX, basis.RightY, basis.RightZ,
            basis.UpX, basis.UpY, basis.UpZ,
            basis.ForwardX, basis.ForwardY, basis.ForwardZ,
            (float)b.Width, (float)b.Height, focal);
        if (!sp.HasValue) return;

        float cx = sp.Value.sx;
        float cy = sp.Value.sy;
        var brush = StateBrush(_ikState);

        // 状态环语义由球+十字颜色承载（reached 绿 / clamped 黄 / unreachable 红）
        var pen = new Pen(brush, 2);
        ctx.DrawEllipse(brush, pen, new Point(cx, cy), 6, 6);
        ctx.DrawEllipse(null, pen, new Point(cx, cy), 12, 12);
        ctx.DrawLine(pen, new Point(cx - 16, cy), new Point(cx + 16, cy));
        ctx.DrawLine(pen, new Point(cx, cy - 16), new Point(cx, cy + 16));
    }

    private static WorldProjector.Basis ComputeBasis(
        float yaw, float pitch, float distance, float tx, float ty, float tz)
    {
        var b = new WorldProjector.Basis();
        WorldProjector.ComputeCameraBasis(tx, ty, tz, yaw, pitch, distance, b);
        return b;
    }

    /// <summary>
    /// 屏幕位移 → 世界平面增量（相机 right/up 平面，深度=相机到目标距离；
    /// 与 GizmoOverlay 的 dist/focal 换算同一约定）。纯函数，单测可断言
    /// 「拖后再投影回屏幕位移一致」。
    /// </summary>
    public static (float dx, float dy, float dz) ComputeDragWorldDelta(
        float dxScreen, float dyScreen, float cameraToGoalDistance, float focal,
        WorldProjector.Basis basis)
    {
        float s = cameraToGoalDistance / MathF.Max(focal, 1f);
        return (
            (dxScreen * basis.RightX - dyScreen * basis.UpX) * s,
            (dxScreen * basis.RightY - dyScreen * basis.UpY) * s,
            (dxScreen * basis.RightZ - dyScreen * basis.UpZ) * s);
    }

    /// <summary>marker 命中测试（投影中心 16px 内）。宿主在 PointerPressed 调用。</summary>
    public bool TryBeginDrag(Point p)
    {
        if (!IsVisibleInViewport) return false;
        var b = Bounds;
        if (b.Width <= 4 || b.Height <= 4) return false;
        var (yaw, pitch, distance, targetX, targetY, targetZ, vw, vh) = _camera;
        float focal = WorldProjector.PerspectiveFocalLength((float)b.Height);
        var basis = ComputeBasis(yaw, pitch, distance, targetX, targetY, targetZ);
        var sp = WorldProjector.Project(
            _goal.x, _goal.y, _goal.z,
            basis.CamX, basis.CamY, basis.CamZ,
            basis.RightX, basis.RightY, basis.RightZ,
            basis.UpX, basis.UpY, basis.UpZ,
            basis.ForwardX, basis.ForwardY, basis.ForwardZ,
            (float)b.Width, (float)b.Height, focal);
        if (!sp.HasValue) return false;
        var dx = (float)(p.X - sp.Value.sx);
        var dy = (float)(p.Y - sp.Value.sy);
        if (MathF.Sqrt(dx * dx + dy * dy) > 16f) return false;
        _lastMouse = p;
        _dragging = true;
        return true;
    }

    public void DragDelta(Point p)
    {
        if (!_dragging) return;
        float dx = (float)(p.X - _lastMouse.X);
        float dy = (float)(p.Y - _lastMouse.Y);
        _lastMouse = p;
        var (yaw, pitch, distance, targetX, targetY, targetZ, vw, vh) = _camera;
        float focal = WorldProjector.PerspectiveFocalLength((float)Bounds.Height);
        var basis = ComputeBasis(yaw, pitch, distance, targetX, targetY, targetZ);
        // 深度 = 相机到目标的距离（相机位 = target - forward*distance）
        float fwdLen = distance;
        var world = ComputeDragWorldDelta(dx, dy, fwdLen, focal, basis);
        // 拖拽即时移动本地目标（渲染反馈），宿主经 OnGoalDelta 累加进播放态
        _goal = (_goal.x + world.dx, _goal.y + world.dy, _goal.z + world.dz);
        InvalidateVisual();
        OnGoalDelta?.Invoke(this, world);
    }

    public void EndDrag()
    {
        if (!_dragging) return;
        _dragging = false;
        InvalidateVisual();
        OnGoalCommit?.Invoke(this, EventArgs.Empty);
    }
}
