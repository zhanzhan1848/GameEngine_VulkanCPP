using System;

namespace PrimalEditor_Avalonia.Components;

/// <summary>AnimationPlayer 组件的多选聚合 VM（character-animation S1，最小实现）。</summary>
public class MSAnimationPlayer : MSComponentBase<AnimationPlayerComponent>
{
    private string? _skeletonPath, _clipPath;
    private int? _clipIndex;
    private float? _speed, _startTime;
    private bool? _playing, _loop;

    public string? SkeletonPath { get => _skeletonPath; set { _skeletonPath = value; OnPropertyChanged(); } }
    public string? ClipPath { get => _clipPath; set { _clipPath = value; OnPropertyChanged(); } }
    public int? ClipIndex { get => _clipIndex; set { _clipIndex = value; OnPropertyChanged(); } }
    public float? Speed { get => _speed; set { if (!Same(_speed, value)) { _speed = value; OnPropertyChanged(); } } }
    public float? StartTime { get => _startTime; set { if (!Same(_startTime, value)) { _startTime = value; OnPropertyChanged(); } } }
    public bool? Playing { get => _playing; set { _playing = value; OnPropertyChanged(); } }
    public bool? Loop { get => _loop; set { _loop = value; OnPropertyChanged(); } }

    public MSAnimationPlayer(MSEntity msEntity) : base(msEntity) { Refresh(); }

    protected override bool UpdateMSComponent()
    {
        if (SelectedComponents.Count == 0) return false;
        _skeletonPath = AggregateString(c => c.SkeletonPath);
        _clipPath = AggregateString(c => c.ClipPath);
        _clipIndex = AggregateInt(c => c.ClipIndex);
        _speed = AggregateFloat(c => c.Speed);
        _startTime = AggregateFloat(c => c.StartTime);
        _playing = AggregateBool(c => c.Playing);
        _loop = AggregateBool(c => c.Loop);
        OnPropertyChanged(nameof(SkeletonPath)); OnPropertyChanged(nameof(ClipPath));
        OnPropertyChanged(nameof(ClipIndex)); OnPropertyChanged(nameof(Speed));
        OnPropertyChanged(nameof(StartTime)); OnPropertyChanged(nameof(Playing));
        OnPropertyChanged(nameof(Loop));
        return true;
    }

    protected override bool UpdateComponents(string propertyName)
    {
        foreach (var c in SelectedComponents)
        {
            switch (propertyName)
            {
                case nameof(SkeletonPath): if (_skeletonPath != null) c.SkeletonPath = _skeletonPath; break;
                case nameof(ClipPath): if (_clipPath != null) c.ClipPath = _clipPath; break;
                case nameof(ClipIndex): if (_clipIndex.HasValue) c.ClipIndex = _clipIndex.Value; break;
                case nameof(Speed): if (_speed.HasValue) c.Speed = _speed.Value; break;
                case nameof(StartTime): if (_startTime.HasValue) c.StartTime = _startTime.Value; break;
                case nameof(Playing): if (_playing.HasValue) c.Playing = _playing.Value; break;
                case nameof(Loop): if (_loop.HasValue) c.Loop = _loop.Value; break;
            }
        }
        return true;
    }

    private string? AggregateString(Func<AnimationPlayerComponent, string> sel)
    {
        string? v = null;
        foreach (var c in SelectedComponents) { var s = sel(c); v = v == null ? s : (v == s ? v : null); }
        return v;
    }

    private bool? AggregateBool(Func<AnimationPlayerComponent, bool> sel)
    {
        bool? v = null;
        foreach (var c in SelectedComponents) { var b = sel(c); v = v == null ? b : (v.Value == b ? v : null); }
        return v;
    }

    private float? AggregateFloat(Func<AnimationPlayerComponent, float> sel)
    {
        float? v = null;
        foreach (var c in SelectedComponents) { var f = sel(c); v = v == null ? f : (Same(v, f) ? v : null); }
        return v;
    }

    private int? AggregateInt(Func<AnimationPlayerComponent, int> sel)
    {
        int? v = null;
        foreach (var c in SelectedComponents) { var e = sel(c); v = v == null ? e : (v.Value == e ? v : null); }
        return v;
    }
}
