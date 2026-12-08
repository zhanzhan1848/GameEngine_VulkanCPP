using System;
using System.Collections.Generic;
using System.Linq;
using PrimalEditor_Avalonia.Native;

namespace PrimalEditor_Avalonia.Sequence;

/// <summary>
/// FK↔IK Snap 与烘焙（character-animation S2-T2.3）。姿态读取经
/// <see cref="ISequencePoseSource"/> seam——引擎实现走 NativeEngineBridge
/// 最近一次求值缓存，单测用桩数据源（姿态回读与关键帧写入解耦）。
///
/// 语义（契约 §3/§4）：
/// - IK→FK Snap：把最近一次求解的链姿态按关节回写 FkKey（欧拉度）。
/// - FK→IK Snap：把绑定末端实体的当前世界位置写为 IkKey 目标。
/// - Bake：逐帧应用 + 求值 + 读姿态 → 纯 FK 轨（F-Curve 键，供动画师精修）。
/// </summary>
public interface ISequencePoseSource
{
    /// <summary>最近一次求值的关节局部姿态（欧拉度 [3] / 米 [3]）。</summary>
    bool TryReadJointLocalPose(uint nativeEntityId, uint jointIndex,
        out float[] rotationEuler, out float[] translation);

    /// <summary>实体世界位置（米）。</summary>
    bool TryReadWorldPosition(uint nativeEntityId, out float[] position);

    /// <summary>关节名解析（别名优先/骨名回退）；未命中 null。</summary>
    uint? ResolveJointIndex(uint nativeEntityId, string joint);
}

/// <summary>NativeEngineBridge 实现（编辑器运行时通道）。</summary>
public sealed class NativeSequencePoseSource : ISequencePoseSource
{
    public static readonly NativeSequencePoseSource Instance = new();

    public bool TryReadJointLocalPose(uint nativeEntityId, uint jointIndex,
        out float[] rotationEuler, out float[] translation)
    {
        rotationEuler = new float[3];
        translation = new float[3];
        return NativeEngineBridge.GetEntityJointLocalPose(
            nativeEntityId, jointIndex, rotationEuler, translation);
    }

    public bool TryReadWorldPosition(uint nativeEntityId, out float[] position)
    {
        position = new float[3];
        if (!NativeEngineBridge.IsLoaded) return false;
        var (x, y, z) = NativeEngineBridge.GetEntityPosition(nativeEntityId);
        position[0] = x; position[1] = y; position[2] = z;
        return true;
    }

    public uint? ResolveJointIndex(uint nativeEntityId, string joint) =>
        NativeEngineBridge.GetEntityJointIndex(nativeEntityId, joint);
}

/// <summary>Snap/Bake 纯函数（文档模型优先：只产键，不直接碰引擎）。</summary>
public static class SequenceSnapBake
{
    /// <summary>
    /// IK→FK Snap（单关节）：当前帧的求解局部姿态 → FkKey（同帧替换型，
    /// 经 <see cref="SequenceUndoActions.AddFkKeyAction"/> 入栈）。AnimateTranslation
    /// 取 false——旋转姿态回写不覆盖平移（引擎 update_translation=0 语义）。
    /// 关节名解析失败 / 姿态读取失败返回 null（调用方跳过并提示）。
    /// </summary>
    public static FkKey? SnapFkKeyFromSolvedPose(ISequencePoseSource src,
        uint nativeEntityId, string joint, int frame)
    {
        var jointIndex = src.ResolveJointIndex(nativeEntityId, joint);
        if (jointIndex == null) return null;
        if (!src.TryReadJointLocalPose(nativeEntityId, jointIndex.Value,
                out var euler, out var translation)) return null;
        return new FkKey
        {
            Frame = frame,
            RotationEuler = (float[])euler.Clone(),
            Translation = (float[])translation.Clone(),
            AnimateTranslation = false,
            Interpolation = KeyInterpolation.Linear,
        };
    }

    /// <summary>
    /// FK→IK Snap（单链）：绑定末端实体当前世界位置 → IkKey 目标。
    /// 极向量默认 (0,1,0)（后续视口拖拽精修）；权重 1（完全 IK）。
    /// 位置读取失败返回 null。
    /// </summary>
    public static IkKey? SnapIkKeyFromBoundTip(ISequencePoseSource src,
        uint tipNativeEntityId, int frame)
    {
        if (!src.TryReadWorldPosition(tipNativeEntityId, out var pos)) return null;
        return new IkKey
        {
            Frame = frame,
            TargetPosition = (float[])pos.Clone(),
            TargetRotationEuler = new float[3],
            PolePosition = new float[] { 0f, 1f, 0f },
            Weight = 1f,
            Interpolation = KeyInterpolation.Linear,
        };
    }

    /// <summary>
    /// Bake：逐帧应用（applyAndEvaluate 由调用方注入——编辑器侧驱动引擎
    /// Clear/下发/Evaluate，测试侧直接喂桩）+ 逐帧读关节局部姿态 → 纯 FK
    /// 键列（帧升序；每帧一键，AnimateTranslation=false 保持 bind 平移）。
    /// 任一帧姿态读取失败即中止并返回 null（B03：不让半成品静默入库）。
    /// </summary>
    public static List<FkKey>? BakeFkKeys(ISequencePoseSource src,
        uint nativeEntityId, uint jointIndex,
        int fromFrame, int toFrame, Action<int> applyAndEvaluate)
    {
        if (toFrame < fromFrame) return null;
        var keys = new List<FkKey>(toFrame - fromFrame + 1);
        for (int frame = fromFrame; frame <= toFrame; frame++)
        {
            applyAndEvaluate(frame);
            if (!src.TryReadJointLocalPose(nativeEntityId, jointIndex,
                    out var euler, out var translation)) return null;
            keys.Add(new FkKey
            {
                Frame = frame,
                RotationEuler = (float[])euler.Clone(),
                Translation = (float[])translation.Clone(),
                AnimateTranslation = false,
                Interpolation = KeyInterpolation.Linear,
            });
        }
        return keys;
    }
}

/// <summary>Bake 批量入库 undo 动作（整轨替换型：Undo 恢复原键列）。</summary>
public sealed class BakeFkKeysAction : PrimalEditor_Avalonia.Common.IUndoRedoAction
{
    private readonly FkTrack _track;
    private readonly List<FkKey> _newKeys;
    private readonly List<FkKey> _oldKeys;

    public string Name => "Sequence Bake FK Keys";
    public BakeFkKeysAction(FkTrack track, List<FkKey> keys)
    {
        _track = track;
        _newKeys = keys;
        _oldKeys = track.Keys.ToList();
    }

    public void Undo()
    {
        _track.Keys.Clear();
        _track.Keys.AddRange(_oldKeys);
    }
    public void Redo()
    {
        _track.Keys.Clear();
        _track.Keys.AddRange(_newKeys);
    }
}
