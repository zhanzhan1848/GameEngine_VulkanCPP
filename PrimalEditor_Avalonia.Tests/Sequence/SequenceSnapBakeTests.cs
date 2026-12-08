using System;
using System.Collections.Generic;
using System.Linq;
using PrimalEditor_Avalonia.Common;
using PrimalEditor_Avalonia.Sequence;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.SequenceNs;

/// <summary>
/// character-animation S2-T2.3 Snap/Bake 契约测试（桩姿态源——姿态回读与
/// 关键帧写入解耦）：
/// - IK→FK Snap：求解局部姿态 → FkKey（欧拉克隆、AnimateTranslation=false、
///   解析失败/读取失败 null）
/// - FK→IK Snap：末端世界位置 → IkKey 目标 + 默认极向量 + 权重 1
/// - Bake：逐帧应用回调 + 读姿态 → 升序键列；中途失败中止返回 null
/// - BakeFkKeysAction：整轨替换 undo 往返
/// </summary>
public sealed class SequenceSnapBakeTests
{
    /// <summary>桩姿态源：j0=绕 z 30°、j1=平移 (2,0,0)；世界位置 (0.6,0.8,0)。</summary>
    private sealed class FakePoseSource : ISequencePoseSource
    {
        public bool FailJointRead;
        public bool FailWorldRead;
        public List<(int Frame, uint Joint)> Applied { get; } = new();

        public bool TryReadJointLocalPose(uint nativeEntityId, uint jointIndex,
            out float[] rotationEuler, out float[] translation)
        {
            rotationEuler = new float[3];
            translation = new float[3];
            if (FailJointRead) return false;
            if (jointIndex == 0)
            {
                rotationEuler[2] = 30f;
            }
            else
            {
                translation[0] = 2f;
            }
            return true;
        }

        public bool TryReadWorldPosition(uint nativeEntityId, out float[] position)
        {
            position = new float[] { 0.6f, 0.8f, 0f };
            return !FailWorldRead;
        }

        public uint? ResolveJointIndex(uint nativeEntityId, string joint) =>
            joint == "joint_tip" ? 1u : joint == "joint_root" ? 0u : null;
    }

    [Fact]
    public void A03_SnapFk_Writes_Solved_Local_Pose()
    {
        var src = new FakePoseSource();
        var key = SequenceSnapBake.SnapFkKeyFromSolvedPose(src, 7, "joint_root", 30);
        Assert.NotNull(key);
        Assert.Equal(30, key.Frame);
        Assert.Equal(30f, key.RotationEuler[2], 5);
        Assert.False(key.AnimateTranslation);   // 旋转回写不清 bind 平移
        Assert.Equal(KeyInterpolation.Linear, key.Interpolation);
    }

    [Fact]
    public void A03_SnapFk_FailPaths_Return_Null()
    {
        var src = new FakePoseSource();
        Assert.Null(SequenceSnapBake.SnapFkKeyFromSolvedPose(src, 7, "nope", 5));   // 别名未命中
        src.FailJointRead = true;
        Assert.Null(SequenceSnapBake.SnapFkKeyFromSolvedPose(src, 7, "joint_root", 5));
    }

    [Fact]
    public void A03_SnapIk_Writes_Bound_Tip_World_Target()
    {
        var src = new FakePoseSource();
        var key = SequenceSnapBake.SnapIkKeyFromBoundTip(src, 9, 12);
        Assert.NotNull(key);
        Assert.Equal(12, key.Frame);
        Assert.Equal(0.6f, key.TargetPosition[0], 5);
        Assert.Equal(0.8f, key.TargetPosition[1], 5);
        Assert.Equal(0f, key.TargetPosition[2], 5);
        Assert.Equal(0f, key.PolePosition[0], 5);
        Assert.Equal(1f, key.PolePosition[1], 5);
        Assert.Equal(1f, key.Weight);
        src.FailWorldRead = true;
        Assert.Null(SequenceSnapBake.SnapIkKeyFromBoundTip(src, 9, 12));
    }

    [Fact]
    public void A03_Bake_Produces_PerFrame_Keys_In_Order()
    {
        var src = new FakePoseSource();
        var applied = new List<int>();
        var keys = SequenceSnapBake.BakeFkKeys(src, 7, 0, 0, 4, frame =>
        {
            applied.Add(frame);
        });
        Assert.NotNull(keys);
        Assert.Equal(5, keys!.Count);
        Assert.Equal(Enumerable.Range(0, 5), applied);   // 逐帧回调序
        Assert.Equal(Enumerable.Range(0, 5), keys.Select(k => k.Frame));   // 帧升序
        Assert.All(keys, k => Assert.False(k.AnimateTranslation));
    }

    [Fact]
    public void A03_Bake_Midway_Read_Failure_Aborts_Null()
    {
        var src = new FakePoseSource();
        var applied = new List<int>();
        var keys = SequenceSnapBake.BakeFkKeys(src, 7, 0, 0, 4, frame =>
        {
            applied.Add(frame);
            src.FailJointRead = frame >= 2;   // 第 2 帧起读失败
        });
        Assert.Null(keys);   // B03：不让半成品静默入库
    }

    [Fact]
    public void A03_Bake_Undo_Restores_Original_Keys()
    {
        var src = new FakePoseSource();
        var track = new FkTrack
        {
            EntityGuid = Guid.NewGuid(),
            Joint = "joint_root",
            Keys = { new FkKey { Frame = 0, RotationEuler = new float[] { 0f, 0f, 5f } } },
        };
        var baked = SequenceSnapBake.BakeFkKeys(src, 7, 0, 0, 2, _ => { })!;
        var action = new BakeFkKeysAction(track, baked);
        action.Redo();
        Assert.Equal(3, track.Keys.Count);
        Assert.Equal(30f, track.Keys[1].RotationEuler[2], 5);   // 烘焙键=桩源恒 30°
        action.Undo();
        Assert.Single(track.Keys);
        Assert.Equal(5f, track.Keys[0].RotationEuler[2], 5);   // 原键恢复
    }
}
