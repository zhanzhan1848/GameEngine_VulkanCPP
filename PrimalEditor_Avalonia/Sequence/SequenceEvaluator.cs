using System;
using System.Collections.Generic;
using System.Linq;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Sequence;

/// <summary>frame 时刻整条序列的求值快照：受轨驱动的实体变换 + 该帧取景相机。</summary>
public sealed class SequenceFrame
{
    /// <summary>有 Transform 轨覆盖的实体 → 该帧应取的变换（不含无轨实体）。</summary>
    public IReadOnlyDictionary<Guid, TransformData> Transforms { get; init; }
        = new Dictionary<Guid, TransformData>();

    /// <summary>CameraCut 命中的相机实体 guid；null = 无 cut 覆盖（回落编辑器相机）。</summary>
    public Guid? CameraEntityGuid { get; init; }

    /// <summary>属性轨采样（sequence S1）：轨求值非空的 (实体, component.property, 值)。</summary>
    public IReadOnlyList<PropertySample> Properties { get; init; } = new List<PropertySample>();

    /// <summary>FK 关节轨采样（character-animation T2.2）：欧拉度 + 局部平移米。</summary>
    public IReadOnlyList<JointPoseSample> JointPoses { get; init; } = new List<JointPoseSample>();

    /// <summary>IK 目标轨采样（character-animation T2.2）：目标/极向量/权重。
    /// 混合语义在应用端（引擎 AnimationPlayer）：weight=0 全 FK、1 全 IK。</summary>
    public IReadOnlyList<IkGoalSample> IkGoals { get; init; } = new List<IkGoalSample>();
}

/// <summary>FK 关节轨单帧采样结果（欧拉度 / 平移米，与 FkKey 同契约）。
/// AnimateTranslation = 段左键的旗标（false = 平移保持 bind，引擎
/// set_sequence_joint_pose 的 update_translation=0 语义）。</summary>
public readonly record struct JointPoseSample(
    Guid EntityGuid, string Joint,
    float RotationX, float RotationY, float RotationZ,
    float TranslationX, float TranslationY, float TranslationZ,
    bool AnimateTranslation);

/// <summary>IK 目标轨单帧采样结果（米 / 度 / 权重 0..1）。</summary>
public readonly record struct IkGoalSample(
    Guid EntityGuid, string Chain,
    float TargetX, float TargetY, float TargetZ,
    float RotationX, float RotationY, float RotationZ,
    float PoleX, float PoleY, float PoleZ,
    float Weight);

/// <summary>属性轨单帧采样结果。</summary>
public readonly record struct PropertySample(Guid EntityGuid, string Component, string Property, float Value);

/// <summary>
/// 纯函数求值器（Part A 核心）。无状态、无随机、无墙钟——同一序列同一帧
/// 任意次求值结果逐位一致，这是 sequence.render 确定性 DoD 的根基。
/// </summary>
public static class SequenceEvaluator
{
    /// <summary>
    /// 单条 Transform 轨在 frame 处的值。帧区间外 clamp 到首/末关键帧值；
    /// 无关键帧返回 null。关键帧的 Interpolation 描述"本帧→右邻帧"的过渡：
    /// Constant 取本帧值保持到右邻帧；Linear 与右邻线性插值。
    /// </summary>
    public static TransformData? Evaluate(TransformTrack track, int frame)
    {
        var keys = track.Keys;
        if (keys.Count == 0) return null;

        // 定位区间：keys[lo].Frame <= frame < keys[lo+1].Frame（frame 在首帧前
        // 或末帧后时 lo 停在边界，等价 clamp）。
        int lo = 0;
        while (lo < keys.Count - 1 && keys[lo + 1].Frame <= frame) lo++;
        var left = keys[lo];
        if (lo == keys.Count - 1 || frame < keys[0].Frame ||
            left.Interpolation == KeyInterpolation.Constant || left.Frame == right().Frame)
            return ToData(left);
        var r = right();
        var t = (frame - left.Frame) / (float)(r.Frame - left.Frame);
        return Lerp(ToData(left), ToData(r), t);

        TransformKey right() => keys[lo + 1];

        static TransformData ToData(TransformKey k) => new()
        {
            PositionX = k.Position[0], PositionY = k.Position[1], PositionZ = k.Position[2],
            RotationX = k.RotationEuler[0], RotationY = k.RotationEuler[1], RotationZ = k.RotationEuler[2],
            ScaleX = k.Scale[0], ScaleY = k.Scale[1], ScaleZ = k.Scale[2],
        };

        static TransformData Lerp(TransformData a, TransformData b, float t) => new()
        {
            PositionX = a.PositionX + (b.PositionX - a.PositionX) * t,
            PositionY = a.PositionY + (b.PositionY - a.PositionY) * t,
            PositionZ = a.PositionZ + (b.PositionZ - a.PositionZ) * t,
            RotationX = a.RotationX + (b.RotationX - a.RotationX) * t,
            RotationY = a.RotationY + (b.RotationY - a.RotationY) * t,
            RotationZ = a.RotationZ + (b.RotationZ - a.RotationZ) * t,
            ScaleX = a.ScaleX + (b.ScaleX - a.ScaleX) * t,
            ScaleY = a.ScaleY + (b.ScaleY - a.ScaleY) * t,
            ScaleZ = a.ScaleZ + (b.ScaleZ - a.ScaleZ) * t,
        };
    }

    /// <summary>
    /// 单条属性轨在 frame 处的标量值。语义与 TransformTrack 完全一致：
    /// 区间外 clamp 首/末关键帧；Constant 取区间左值保持到右邻帧；Linear 与
    /// 右邻线性插值；无关键帧返回 null。空轨/不支持属性返回 null。
    /// </summary>
    public static float? EvaluateProperty(PropertyTrack track, int frame)
    {
        if (track.Keys.Count == 0 || !PropertyTrack.IsSupported(track.Component, track.Property))
            return null;
        var keys = track.Keys;
        int lo = 0;
        while (lo < keys.Count - 1 && keys[lo + 1].Frame <= frame) lo++;
        var left = keys[lo];
        if (lo == keys.Count - 1 || frame < keys[0].Frame ||
            left.Interpolation == KeyInterpolation.Constant)
            return left.Value;
        var right = keys[lo + 1];
        if (right.Frame == left.Frame) return left.Value;
        var t = (frame - left.Frame) / (float)(right.Frame - left.Frame);
        return left.Value + (right.Value - left.Value) * t;
    }

    // ----------------------------------------------------------------------
    // FK / IK 轨（character-animation T2.2，契约 §4）
    // ----------------------------------------------------------------------

    /// <summary>
    /// 三次贝塞尔段在 frame 处的参数 t 与各分量值。x(t) 求解用固定 32 次
    /// 二分（无早退、无收敛判据——逐位确定性 DoD；句柄帧分量在求解前钳进
    /// 区间保证 x 单调）。返回 t（供同段多分量共享同一插值参数）。
    /// </summary>
    public static float BezierParameter(
        float f0, float f1, CurveHandle? outHandle, CurveHandle? inHandle, int frame)
    {
        float span = f1 - f0;
        if (span <= 0f) return 0f;

        // 句柄帧分量钳进 [f0, f1]（x 单调保证）；null = 自动 (span/3, 0) 直线。
        float c1x = f0 + (outHandle?.DeltaFrame ?? span / 3f);
        float c2x = f1 + (inHandle?.DeltaFrame ?? -span / 3f);
        c1x = Math.Clamp(c1x, f0, f1);
        c2x = Math.Clamp(c2x, f0, f1);

        float target = frame;
        float lo = 0f, hi = 1f, t = 0.5f;
        for (int i = 0; i < 32; i++)
        {
            t = (lo + hi) * 0.5f;
            // x(t) = (1-t)³f0 + 3(1-t)²t·c1x + 3(1-t)t²·c2x + t³f1
            float u = 1f - t;
            float x = u*u*u*f0 + 3f*u*u*t*c1x + 3f*u*t*t*c2x + t*t*t*f1;
            if (x < target) lo = t; else hi = t;
        }
        return t;
    }

    /// <summary>给定段参数 t 的贝塞尔值分量（控制点值分量不钳——允许过冲）。</summary>
    public static float BezierValue(float v0, float v1, float c1v, float c2v, float t)
    {
        float u = 1f - t;
        return u*u*u*v0 + 3f*u*u*t*c1v + 3f*u*t*t*c2v + t*t*t*v1;
    }

    /// <summary>自动/显式句柄的贝塞尔控制值分量。</summary>
    private static float HandleValue(CurveHandle? h, bool isIn, float v) =>
        h == null ? v : v + h.DeltaValue;
    private static float HandleFrame(CurveHandle? h, bool isIn, float f0, float f1)
    {
        float span = f1 - f0;
        float df = h?.DeltaFrame ?? (isIn ? -span / 3f : span / 3f);
        float f = (isIn ? f1 : f0) + df;
        return Math.Clamp(f, f0, f1);
    }

    /// <summary>
    /// 单条 FK 轨在 frame 处的关节姿态。区间外 clamp 首/末关键帧；插值语义
    /// 同 TransformTrack（Linear/Constant）+ Bezier（欧拉与平移逐分量共享
    /// 同一段参数 t）。无关键帧返回 null。
    /// </summary>
    public static JointPoseSample? Evaluate(FkTrack track, int frame)
    {
        var keys = track.Keys;
        if (keys.Count == 0) return null;

        int lo = 0;
        while (lo < keys.Count - 1 && keys[lo + 1].Frame <= frame) lo++;
        var left = keys[lo];
        if (lo == keys.Count - 1 || frame < keys[0].Frame ||
            left.Interpolation == KeyInterpolation.Constant)
            return ToSample(track, left);
        var right = keys[lo + 1];
        if (right.Frame == left.Frame) return ToSample(track, left);

        float t;
        float[] a, b, ca = null!, cb = null!;
        bool bezier = left.Interpolation == KeyInterpolation.Bezier;
        if (bezier)
        {
            t = BezierParameter(left.Frame, right.Frame, left.OutHandle, right.InHandle, frame);
            // 值控制点：左键出句柄 / 右键入句柄（值分量 = 键值 + 句柄偏移）
            a = left.RotationEuler; b = right.RotationEuler;
            ca = new[]
            {
                HandleValue(left.OutHandle, false, left.RotationEuler[0]),
                HandleValue(left.OutHandle, false, left.RotationEuler[1]),
                HandleValue(left.OutHandle, false, left.RotationEuler[2]),
            };
            cb = new[]
            {
                HandleValue(right.InHandle, true, right.RotationEuler[0]),
                HandleValue(right.InHandle, true, right.RotationEuler[1]),
                HandleValue(right.InHandle, true, right.RotationEuler[2]),
            };
        }
        else
        {
            t = (frame - left.Frame) / (float)(right.Frame - left.Frame);
            a = left.RotationEuler; b = right.RotationEuler;
        }

        float rx, ry, rz, tx, ty, tz;
        if (bezier)
        {
            rx = BezierValue(a[0], b[0], ca[0], cb[0], t);
            ry = BezierValue(a[1], b[1], ca[1], cb[1], t);
            rz = BezierValue(a[2], b[2], ca[2], cb[2], t);
        }
        else
        {
            rx = a[0] + (b[0] - a[0]) * t;
            ry = a[1] + (b[1] - a[1]) * t;
            rz = a[2] + (b[2] - a[2]) * t;
        }

        // 平移分量走同一插值语义
        float[] ta = left.Translation, tb = right.Translation;
        if (bezier)
        {
            float[] tca =
            {
                HandleValue(left.OutHandle, false, left.Translation[0]),
                HandleValue(left.OutHandle, false, left.Translation[1]),
                HandleValue(left.OutHandle, false, left.Translation[2]),
            };
            float[] tcb =
            {
                HandleValue(right.InHandle, true, right.Translation[0]),
                HandleValue(right.InHandle, true, right.Translation[1]),
                HandleValue(right.InHandle, true, right.Translation[2]),
            };
            tx = BezierValue(ta[0], tb[0], tca[0], tcb[0], t);
            ty = BezierValue(ta[1], tb[1], tca[1], tcb[1], t);
            tz = BezierValue(ta[2], tb[2], tca[2], tcb[2], t);
        }
        else
        {
            tx = ta[0] + (tb[0] - ta[0]) * t;
            ty = ta[1] + (tb[1] - ta[1]) * t;
            tz = ta[2] + (tb[2] - ta[2]) * t;
        }

        return new JointPoseSample(track.EntityGuid, track.Joint, rx, ry, rz, tx, ty, tz,
            left.AnimateTranslation);

        static JointPoseSample ToSample(FkTrack tr, FkKey k) => new(
            tr.EntityGuid, tr.Joint,
            k.RotationEuler[0], k.RotationEuler[1], k.RotationEuler[2],
            k.Translation[0], k.Translation[1], k.Translation[2],
            k.AnimateTranslation);
    }

    /// <summary>
    /// 单条 IK 轨在 frame 处的目标/极向量/权重。区间外 clamp；权重 clamp 到
    /// 0..1（契约：0=全 FK、1=全 IK）；插值语义同 FK 轨。
    /// </summary>
    public static IkGoalSample? EvaluateIk(IkTrack track, int frame)
    {
        var keys = track.Keys;
        if (keys.Count == 0) return null;

        int lo = 0;
        while (lo < keys.Count - 1 && keys[lo + 1].Frame <= frame) lo++;
        var left = keys[lo];
        if (lo == keys.Count - 1 || frame < keys[0].Frame ||
            left.Interpolation == KeyInterpolation.Constant)
            return ToSample(track, left);
        var right = keys[lo + 1];
        if (right.Frame == left.Frame) return ToSample(track, left);

        bool bezier = left.Interpolation == KeyInterpolation.Bezier;
        float t = bezier
            ? BezierParameter(left.Frame, right.Frame, left.OutHandle, right.InHandle, frame)
            : (frame - left.Frame) / (float)(right.Frame - left.Frame);

        float tx, ty, tz, rx, ry, rz, px, py, pz, w;
        if (bezier)
        {
            tx = BezierValue(left.TargetPosition[0], right.TargetPosition[0],
                HandleValue(left.OutHandle, false, left.TargetPosition[0]),
                HandleValue(right.InHandle, true, right.TargetPosition[0]), t);
            ty = BezierValue(left.TargetPosition[1], right.TargetPosition[1],
                HandleValue(left.OutHandle, false, left.TargetPosition[1]),
                HandleValue(right.InHandle, true, right.TargetPosition[1]), t);
            tz = BezierValue(left.TargetPosition[2], right.TargetPosition[2],
                HandleValue(left.OutHandle, false, left.TargetPosition[2]),
                HandleValue(right.InHandle, true, right.TargetPosition[2]), t);
            rx = BezierValue(left.TargetRotationEuler[0], right.TargetRotationEuler[0],
                HandleValue(left.OutHandle, false, left.TargetRotationEuler[0]),
                HandleValue(right.InHandle, true, right.TargetRotationEuler[0]), t);
            ry = BezierValue(left.TargetRotationEuler[1], right.TargetRotationEuler[1],
                HandleValue(left.OutHandle, false, left.TargetRotationEuler[1]),
                HandleValue(right.InHandle, true, right.TargetRotationEuler[1]), t);
            rz = BezierValue(left.TargetRotationEuler[2], right.TargetRotationEuler[2],
                HandleValue(left.OutHandle, false, left.TargetRotationEuler[2]),
                HandleValue(right.InHandle, true, right.TargetRotationEuler[2]), t);
            px = BezierValue(left.PolePosition[0], right.PolePosition[0],
                HandleValue(left.OutHandle, false, left.PolePosition[0]),
                HandleValue(right.InHandle, true, right.PolePosition[0]), t);
            py = BezierValue(left.PolePosition[1], right.PolePosition[1],
                HandleValue(left.OutHandle, false, left.PolePosition[1]),
                HandleValue(right.InHandle, true, right.PolePosition[1]), t);
            pz = BezierValue(left.PolePosition[2], right.PolePosition[2],
                HandleValue(left.OutHandle, false, left.PolePosition[2]),
                HandleValue(right.InHandle, true, right.PolePosition[2]), t);
            w = BezierValue(left.Weight, right.Weight,
                HandleValue(left.OutHandle, false, left.Weight),
                HandleValue(right.InHandle, true, right.Weight), t);
        }
        else
        {
            tx = left.TargetPosition[0] + (right.TargetPosition[0] - left.TargetPosition[0]) * t;
            ty = left.TargetPosition[1] + (right.TargetPosition[1] - left.TargetPosition[1]) * t;
            tz = left.TargetPosition[2] + (right.TargetPosition[2] - left.TargetPosition[2]) * t;
            rx = left.TargetRotationEuler[0] + (right.TargetRotationEuler[0] - left.TargetRotationEuler[0]) * t;
            ry = left.TargetRotationEuler[1] + (right.TargetRotationEuler[1] - left.TargetRotationEuler[1]) * t;
            rz = left.TargetRotationEuler[2] + (right.TargetRotationEuler[2] - left.TargetRotationEuler[2]) * t;
            px = left.PolePosition[0] + (right.PolePosition[0] - left.PolePosition[0]) * t;
            py = left.PolePosition[1] + (right.PolePosition[1] - left.PolePosition[1]) * t;
            pz = left.PolePosition[2] + (right.PolePosition[2] - left.PolePosition[2]) * t;
            w = left.Weight + (right.Weight - left.Weight) * t;
        }

        return new IkGoalSample(track.EntityGuid, track.Chain,
            tx, ty, tz, rx, ry, rz, px, py, pz, Math.Clamp(w, 0f, 1f));

        static IkGoalSample ToSample(IkTrack tr, IkKey k) => new(
            tr.EntityGuid, tr.Chain,
            k.TargetPosition[0], k.TargetPosition[1], k.TargetPosition[2],
            k.TargetRotationEuler[0], k.TargetRotationEuler[1], k.TargetRotationEuler[2],
            k.PolePosition[0], k.PolePosition[1], k.PolePosition[2],
            Math.Clamp(k.Weight, 0f, 1f));
    }

    /// <summary>
    /// 事件轨在 (fromFrame, toFrame] 区间内应触发的事件（sequence S2）。
    /// 播放推进专用——调度器保证每个事件在播放生命周期内恰一次；
    /// seek 跳帧不走此口（合同"seek 不误触业务事件"）。
    /// 区间左开右含：from 帧的事件已在上一步触发过，to 帧的在本步触发。
    /// 返回按 (Frame, Event) Ordinal 排序（确定性）。
    /// </summary>
    public static List<EventKey> EventsBetween(SequenceDocument doc, int fromFrame, int toFrame)
    {
        var result = new List<EventKey>();
        if (toFrame <= fromFrame) return result;   // 不后退（回绕由调度器显式处理）
        foreach (var track in doc.Tracks.OfType<EventTrack>())
            foreach (var key in track.Keys)
                if (key.Frame > fromFrame && key.Frame <= toFrame)
                    result.Add(key);
        result.Sort((a, b) => a.Frame != b.Frame ? a.Frame.CompareTo(b.Frame)
                                                : string.CompareOrdinal(a.Event, b.Event));
        return result;
    }

    /// <summary>半开区间 [StartFrame, EndFrame) 查找 shot；越界/无效 shot 跳过。</summary>
    public static CameraShot? FindShot(CameraCutTrack track, int frame)
    {
        foreach (var shot in track.Shots)
            if (frame >= shot.StartFrame && frame < shot.EndFrame)
                return shot;
        return null;
    }

    /// <summary>frame 时刻整条序列快照。DurationFrames 之外的 frame 不 clamp
    /// （轨求值自行 clamp；cut 不命中即回落）——调用方负责帧区间合法性。</summary>
    public static SequenceFrame Evaluate(SequenceDocument doc, int frame)
    {
        var transforms = new Dictionary<Guid, TransformData>();
        Guid? camera = null;
        var properties = new List<PropertySample>();
        var jointPoses = new List<JointPoseSample>();
        var ikGoals = new List<IkGoalSample>();
        foreach (var track in doc.Tracks)
        {
            switch (track)
            {
                case TransformTrack tt:
                    var data = Evaluate(tt, frame);
                    if (data.HasValue) transforms[tt.EntityGuid] = data.Value;
                    break;
                case CameraCutTrack ct:
                    camera ??= FindShot(ct, frame)?.CameraEntityGuid;
                    break;
                case PropertyTrack pt:
                    var value = EvaluateProperty(pt, frame);
                    if (value.HasValue)
                        properties.Add(new PropertySample(pt.EntityGuid, pt.Component, pt.Property, value.Value));
                    break;
                case FkTrack ft:
                    var pose = Evaluate(ft, frame);
                    if (pose.HasValue) jointPoses.Add(pose.Value);
                    break;
                case IkTrack it:
                    var goal = EvaluateIk(it, frame);
                    if (goal.HasValue) ikGoals.Add(goal.Value);
                    break;
            }
        }
        return new SequenceFrame
        {
            Transforms = transforms,
            CameraEntityGuid = camera,
            Properties = properties,
            JointPoses = jointPoses,
            IkGoals = ikGoals,
        };
    }
}
