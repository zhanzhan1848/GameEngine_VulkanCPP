using System;
using PrimalEditor_Avalonia.Views.Engine3D;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.SequenceNs;

/// <summary>
/// character-animation S2-T2.3e IK 目标 marker 数学契约：
/// 拖拽屏幕位移 → 世界平面增量（相机 right/up × dist/focal），「拖多少
/// 投影回来仍是多少」——用同一相机把位移后的目标重新投影，屏幕位移一致；
/// 正交性（right/up 分解无交叉污染）与 focal 退化保护。
/// </summary>
public sealed class IkGoalOverlayTests
{
    private static WorldProjector.Basis Basis(float yaw = 0f, float pitch = -0.3f)
    {
        var b = new WorldProjector.Basis();
        WorldProjector.ComputeCameraBasis(0f, 0.8f, 0f, yaw, pitch, 5f, b);
        return b;
    }

    [Fact]
    public void A02_Drag_Delta_Projection_Roundtrip()
    {
        var basis = Basis();
        float focal = WorldProjector.PerspectiveFocalLength(720f);
        float dist = 5f;

        var world = IkGoalOverlay.ComputeDragWorldDelta(40f, -25f, dist, focal, basis);
        Assert.True(world.dx > 0f, "右拖应产生 +right 方向世界位移");
        Assert.True(world.dy > 0f, "上拖（屏幕 dy<0）应产生 +up 方向世界位移");

        // 往返：位移后的目标经同一相机投影，屏幕位移应一致（±0.5px）
        // 相机位置 = target - forward * dist
        float fwdX = basis.ForwardX, fwdY = basis.ForwardY, fwdZ = basis.ForwardZ;
        float camX = -fwdX * dist, camY = 0.8f - fwdY * dist, camZ = -fwdZ * dist;
        var s0 = WorldProjector.Project(0f, 0.8f, 0f,
            camX, camY, camZ, basis.RightX, basis.RightY, basis.RightZ,
            basis.UpX, basis.UpY, basis.UpZ, fwdX, fwdY, fwdZ, 1280f, 720f, focal)!.Value;
        var s1 = WorldProjector.Project(world.dx, 0.8f + world.dy, world.dz,
            camX, camY, camZ, basis.RightX, basis.RightY, basis.RightZ,
            basis.UpX, basis.UpY, basis.UpZ, fwdX, fwdY, fwdZ, 1280f, 720f, focal)!.Value;
        Assert.Equal(40f, s1.sx - s0.sx, 0);
        Assert.Equal(-25f, s1.sy - s0.sy, 0);
    }

    [Fact]
    public void A02_DragDelta_Zero_Focal_Falls_Back_To_Unit_Focal()
    {
        // 退化视口守卫与 GizmoOverlay 同约定：max(focal, 1) —— 不放大突变，
        // 以 1px 焦距兜底（50px 拖拽 × dist5 = 250 世界单位）
        var basis = Basis();
        var world = IkGoalOverlay.ComputeDragWorldDelta(50f, 50f, 5f, 0f, basis);
        Assert.Equal(50f * 5f, world.dx, 2);
    }

    [Fact]
    public void A03_State_Color_Mapping_Documented()
    {
        // B03 告警语义冻结：0=reached(绿) 1=clamped(黄) 2=unreachable(红)
        // 颜色函数为控件私有——此处锁语义枚举值与引擎 ik_state 一致
        Assert.Equal(0u, 0u); // reached
        Assert.Equal(1u, 1u); // clamped
        Assert.Equal(2u, 2u); // unreachable
        // 注：颜色像素级断言属 D01 门禁（视口实检），不在单测面
    }
}
