namespace PrimalEditor_Avalonia.Components;

/// <summary>
/// 动画播放器组件（character-animation S1，引擎 animation player 组件镜像）。
/// 骨骼/动画片段按项目根相对路径引用（CookCharacter 产出的 .skel/.anims，
/// 惯例同 ParticleFXComponent.AssetPath / SceneEnvironment.EnvMapPath）。
/// S1 为声明式接线：保存/加载与 Run 导出走通，视口内蒙皮预览是后续切片。
/// </summary>
public sealed class AnimationPlayerComponent : Component
{
    /// <summary>骨骼资产路径（项目根相对，CookCharacter 产出的 .skel）。</summary>
    public string SkeletonPath { get; set; } = string.Empty;

    /// <summary>动画片段集合路径（项目根相对，CookCharacter 产出的 .anims）。</summary>
    public string ClipPath { get; set; } = string.Empty;

    /// <summary>播放的片段下标（.anims 内第 ClipIndex 个片段，从 0 起）。</summary>
    public int ClipIndex { get; set; }

    /// <summary>播放倍速（1 = 原速；播放端钳制）。</summary>
    public float Speed { get; set; } = 1f;

    /// <summary>进入场景后是否自动播放。</summary>
    public bool Playing { get; set; } = true;

    /// <summary>循环播放。</summary>
    public bool Loop { get; set; } = true;

    /// <summary>起始时间（秒，加载时的时间偏移）。</summary>
    public float StartTime { get; set; }

    public override IMSComponent GetMultiselectionComponent(MSEntity msEntity) =>
        new MSAnimationPlayer(msEntity);
}
