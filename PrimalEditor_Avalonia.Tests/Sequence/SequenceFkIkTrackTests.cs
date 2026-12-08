using System;
using System.IO;
using System.Linq;
using PrimalEditor_Avalonia.Sequence;
using Xunit;

namespace PrimalEditor_Avalonia.Tests.SequenceNs;

/// <summary>
/// character-animation T2.2 FK/IK 轨契约测试（契约 §4/§5 编辑器侧）：
/// FK linear/constant/clamp 语义；Bezier 句柄（null=直线等价、slow-in 偏离、
/// 固定 32 次二分逐位确定、端帧取键值）；IK 权重 clamp/线性混合；整帧快照
/// 聚合；行导出（seqfk/seqik + Bezier 句柄 4 float）；.pseq 多态往返；
/// FK/IK 关键帧增删 undo（同帧替换型）。
/// </summary>
public sealed class SequenceFkIkTrackTests
{
    private static FkTrack MakeFkTrack() => new()
    {
        EntityGuid = Guid.NewGuid(),
        Joint = "right_arm",
        Keys =
        {
            new FkKey
            {
                Frame = 0,
                RotationEuler = new float[] { 0f, 0f, 0f },
                Translation = new float[] { 0f, 0f, 0f },
                Interpolation = KeyInterpolation.Linear,
            },
            new FkKey
            {
                Frame = 60,
                RotationEuler = new float[] { 0f, 0f, 90f },
                Translation = new float[] { 1f, 0f, 0f },
            },
        },
    };

    private static IkTrack MakeIkTrack() => new()
    {
        EntityGuid = Guid.NewGuid(),
        Chain = "right_arm",
        Keys =
        {
            new IkKey
            {
                Frame = 0,
                TargetPosition = new float[] { 1f, 0f, 0f },
                PolePosition = new float[] { 0f, 1f, 0f },
                Weight = 0f,
            },
            new IkKey
            {
                Frame = 60,
                TargetPosition = new float[] { 1f, 1f, 0f },
                PolePosition = new float[] { 0f, 1f, 1f },
                Weight = 1f,
            },
        },
    };

    // ------------------------------------------------------------------
    // FK：linear / constant / clamp
    // ------------------------------------------------------------------

    [Fact]
    public void A01_Fk_Linear_MidFrame()
    {
        var track = MakeFkTrack();
        var f0 = SequenceEvaluator.Evaluate(track, 0)!.Value;
        var f30 = SequenceEvaluator.Evaluate(track, 30)!.Value;
        var f60 = SequenceEvaluator.Evaluate(track, 60)!.Value;
        Assert.Equal(0f, f0.RotationZ);
        Assert.Equal(45f, f30.RotationZ, 5);
        Assert.Equal(90f, f60.RotationZ, 5);
        Assert.Equal(0.5f, f30.TranslationX, 5);
    }

    [Fact]
    public void A01_Fk_Constant_HoldsLeftValue()
    {
        var track = MakeFkTrack();
        track.Keys[0].Interpolation = KeyInterpolation.Constant;
        var f59 = SequenceEvaluator.Evaluate(track, 59)!.Value;
        Assert.Equal(0f, f59.RotationZ);
        Assert.Equal(90f, SequenceEvaluator.Evaluate(track, 60)!.Value.RotationZ, 5);
    }

    [Fact]
    public void A01_Fk_Clamp_OutsideRange()
    {
        var track = MakeFkTrack();
        // 帧区间外 clamp：-5 → 首键；100 → 末键
        Assert.Equal(0f, SequenceEvaluator.Evaluate(track, -5)!.Value.RotationZ);
        Assert.Equal(90f, SequenceEvaluator.Evaluate(track, 100)!.Value.RotationZ, 5);
    }

    [Fact]
    public void A01_Fk_EmptyTrack_ReturnsNull()
    {
        var track = new FkTrack { EntityGuid = Guid.NewGuid(), Joint = "x" };
        Assert.Null(SequenceEvaluator.Evaluate(track, 10));
    }

    // ------------------------------------------------------------------
    // Bezier F-Curve
    // ------------------------------------------------------------------

    [Fact]
    public void A01_Bezier_NullHandles_Equals_Linear()
    {
        var track = MakeFkTrack();
        track.Keys[0].Interpolation = KeyInterpolation.Bezier;   // 句柄全 null
        var linear = SequenceEvaluator.Evaluate(MakeFkTrack(), 30)!.Value;
        var bezier = SequenceEvaluator.Evaluate(track, 30)!.Value;
        Assert.Equal(linear.RotationZ, bezier.RotationZ, 4);
        Assert.Equal(linear.TranslationX, bezier.TranslationX, 4);
    }

    [Fact]
    public void A01_Bezier_ValueHandle_Deviates_From_Linear_With_Exact_Oracle()
    {
        // 值句柄上凸：左键出句柄 ΔV=+45（c1v=45），其余自动（x 直线）。t=0.5 时
        // y = 0.125·0 + 0.375·45 + 0.375·90 + 0.125·90 = 61.875 —— 精确 oracle。
        var track = MakeFkTrack();
        track.Keys[0].Interpolation = KeyInterpolation.Bezier;
        track.Keys[0].OutHandle = new CurveHandle { DeltaFrame = 20f, DeltaValue = 45f };
        var mid = SequenceEvaluator.Evaluate(track, 30)!.Value;
        Assert.Equal(61.875f, mid.RotationZ, 3);
    }

    [Fact]
    public void A01_Bezier_Endpoints_Exact_And_Deterministic()
    {
        var track = MakeFkTrack();
        track.Keys[0].Interpolation = KeyInterpolation.Bezier;
        track.Keys[0].OutHandle = new CurveHandle { DeltaFrame = 5f, DeltaValue = 10f };
        track.Keys[1].InHandle = new CurveHandle { DeltaFrame = -5f, DeltaValue = -10f };
        Assert.Equal(0f, SequenceEvaluator.Evaluate(track, 0)!.Value.RotationZ, 5);
        Assert.Equal(90f, SequenceEvaluator.Evaluate(track, 60)!.Value.RotationZ, 4);
        // 固定 32 次二分：重复求值逐位一致
        var a = SequenceEvaluator.Evaluate(track, 37)!.Value;
        var b = SequenceEvaluator.Evaluate(track, 37)!.Value;
        Assert.Equal(a.RotationZ, b.RotationZ);
        Assert.Equal(a.TranslationX, b.TranslationX);
    }

    [Fact]
    public void A01_BezierParameter_Monotone()
    {
        var outH = new CurveHandle { DeltaFrame = 10f, DeltaValue = 0f };
        var inH = new CurveHandle { DeltaFrame = -10f, DeltaValue = 0f };
        float prev = -1f;
        for (int f = 0; f <= 60; f += 10)
        {
            float t = SequenceEvaluator.BezierParameter(0, 60, outH, inH, f);
            Assert.True(t > prev || (f == 0 && t == prev), $"t 非单调: f={f} t={t}");
            prev = t;
        }
    }

    // ------------------------------------------------------------------
    // IK：clamp / 线性 / 快照聚合
    // ------------------------------------------------------------------

    [Fact]
    public void A02_Ik_Weight_Clamped()
    {
        var track = MakeIkTrack();
        track.Keys[0].Weight = 1.5f;
        track.Keys[1].Weight = 1f;
        Assert.Equal(1f, SequenceEvaluator.EvaluateIk(track, 0)!.Value.Weight);
        track.Keys[0].Weight = -0.2f;
        Assert.Equal(0f, SequenceEvaluator.EvaluateIk(track, 0)!.Value.Weight);
    }

    [Fact]
    public void A02_Ik_Linear_TargetPoleWeight()
    {
        var track = MakeIkTrack();
        var mid = SequenceEvaluator.EvaluateIk(track, 30)!.Value;
        Assert.Equal(1f, mid.TargetX, 5);
        Assert.Equal(0.5f, mid.TargetY, 5);
        Assert.Equal(0.5f, mid.PoleZ, 5);
        Assert.Equal(0.5f, mid.Weight, 5);
    }

    [Fact]
    public void A02_Ik_EmptyTrack_ReturnsNull()
    {
        var track = new IkTrack { EntityGuid = Guid.NewGuid(), Chain = "x" };
        Assert.Null(SequenceEvaluator.EvaluateIk(track, 10));
    }

    [Fact]
    public void A02_FrameSnapshot_Aggregates_FkIk()
    {
        var fk = MakeFkTrack();
        var ik = MakeIkTrack();
        var doc = new SequenceDocument
        {
            Fps = 60,
            DurationFrames = 120,
            Tracks = { fk, ik },
        };
        var frame = SequenceEvaluator.Evaluate(doc, 30);
        Assert.Single(frame.JointPoses);
        Assert.Single(frame.IkGoals);
        Assert.Equal("right_arm", frame.JointPoses[0].Joint);
        Assert.Equal(fk.EntityGuid, frame.JointPoses[0].EntityGuid);
        Assert.Equal("right_arm", frame.IkGoals[0].Chain);
        Assert.Equal(ik.EntityGuid, frame.IkGoals[0].EntityGuid);
    }

    // ------------------------------------------------------------------
    // 行导出（Player 复现链契约，两端一一对应）
    // ------------------------------------------------------------------

    [Fact]
    public void A03_Rows_FkIk_Format()
    {
        var fk = MakeFkTrack();
        var ik = MakeIkTrack();
        var doc = new SequenceDocument { Fps = 60, DurationFrames = 120, Tracks = { fk, ik } };
        var (lines, skipped) = SequenceRows.Build(doc, _ => "arm_root");
        Assert.Empty(skipped);
        Assert.Contains($"seqfk \"arm_root\" \"right_arm\" 2", lines);
        // 线性键行：frame rx ry rz tx ty tz interp animTrans
        Assert.Contains("seqfkkey 60 0 0 90 1 0 0 0 0", lines);
        Assert.Contains($"seqik \"arm_root\" \"right_arm\" 2", lines);
        Assert.Contains("seqikkey 60 1 1 0 0 0 0 0 1 1 1 0", lines);
    }

    [Fact]
    public void A03_Rows_Bezier_Appends_Handles()
    {
        // 行格式契约：句柄按【键】导出（每键行带自己的 In/Out）——段求值端
        // （Player 解析）从相邻两键的行各取所需（左键出句柄 + 右键入句柄）。
        var fk = MakeFkTrack();
        fk.Keys[0].Interpolation = KeyInterpolation.Bezier;
        fk.Keys[0].OutHandle = new CurveHandle { DeltaFrame = 5f, DeltaValue = 2.5f };
        fk.Keys[0].InHandle = new CurveHandle { DeltaFrame = -7f, DeltaValue = -3f };
        var doc = new SequenceDocument { Tracks = { fk } };
        var (lines, _) = SequenceRows.Build(doc, _ => "root");
        var key = lines.Single(l => l.StartsWith("seqfkkey 0 "));
        Assert.EndsWith("2 0 5 2.5 -7 -3", key);   // interp animTrans + 句柄 4 float
    }

    [Fact]
    public void A03_Rows_Skips_Unresolved_Entity()
    {
        var fk = MakeFkTrack();
        var doc = new SequenceDocument { Tracks = { fk } };
        var (lines, skipped) = SequenceRows.Build(doc, _ => null);
        Assert.DoesNotContain(lines, l => l.StartsWith("seqfk"));
        Assert.Contains("fk:right_arm", skipped);
    }

    // ------------------------------------------------------------------
    // 持久化（多态往返）与 Undo
    // ------------------------------------------------------------------

    [Fact]
    public void A03_SaveLoad_RoundTrip_Preserves_FkIk()
    {
        var path = Path.Combine(Path.GetTempPath(), $"seq_fkik_{Guid.NewGuid():N}.pseq");
        try
        {
            var doc = new SequenceDocument { Fps = 60, DurationFrames = 120, Tracks = { MakeFkTrack(), MakeIkTrack() } };
            doc.Tracks.OfType<FkTrack>().First().Keys[0].OutHandle =
                new CurveHandle { DeltaFrame = 4f, DeltaValue = 1.5f };
            doc.Save(path);

            var loaded = SequenceDocument.Load(path);
            var fk = loaded.Tracks.OfType<FkTrack>().Single();
            var ik = loaded.Tracks.OfType<IkTrack>().Single();
            Assert.Equal("right_arm", fk.Joint);
            Assert.Equal(90f, fk.Keys[1].RotationEuler[2]);
            Assert.Equal(4f, fk.Keys[0].OutHandle!.DeltaFrame);
            Assert.Equal("right_arm", ik.Chain);
            Assert.Equal(1f, ik.Keys[1].Weight);
            Assert.Equal(0f, ik.Keys[0].Weight);
            // 求值器在往返后的快照一致（30 帧中点）
            var a = SequenceEvaluator.Evaluate(doc, 30).JointPoses[0];
            var b = SequenceEvaluator.Evaluate(loaded, 30).JointPoses[0];
            Assert.Equal(a.RotationZ, b.RotationZ);
        }
        finally
        {
            if (File.Exists(path)) File.Delete(path);
        }
    }

    [Fact]
    public void A03_Undo_AddFkKey_ReplacesSameFrame()
    {
        var track = MakeFkTrack();
        var replacement = new FkKey { Frame = 60, RotationEuler = new float[] { 0f, 0f, 45f } };
        var action = new SequenceUndoActions.AddFkKeyAction(track, replacement);
        action.Redo();
        Assert.Equal(2, track.Keys.Count);
        Assert.Equal(45f, track.Keys[1].RotationEuler[2]);   // 同帧替换
        action.Undo();
        Assert.Equal(2, track.Keys.Count);
        Assert.Equal(90f, track.Keys[1].RotationEuler[2]);   // 原键恢复
    }

    [Fact]
    public void A03_Undo_RemoveIkKey_RestoresIndex()
    {
        var track = MakeIkTrack();
        var key = track.Keys[1];
        var action = new SequenceUndoActions.RemoveIkKeyAction(track, key);
        action.Redo();
        Assert.Single(track.Keys);
        action.Undo();
        Assert.Equal(2, track.Keys.Count);
        Assert.Same(key, track.Keys[1]);   // 原位恢复
    }
}
