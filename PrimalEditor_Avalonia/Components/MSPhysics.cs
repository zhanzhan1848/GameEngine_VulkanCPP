using System;

namespace PrimalEditor_Avalonia.Components;

/// <summary>Collider 组件的多选聚合 VM（最小实现）。</summary>
public class MSCollider : MSComponentBase<ColliderComponent>
{
    private int? _shape;
    private float? _halfX, _halfY, _halfZ;
    private bool? _isTrigger;
    private int? _layer;

    public int? Shape { get => _shape; set { _shape = value; OnPropertyChanged(); } }
    public float? HalfX { get => _halfX; set { if (!Same(_halfX, value)) { _halfX = value; OnPropertyChanged(); } } }
    public float? HalfY { get => _halfY; set { if (!Same(_halfY, value)) { _halfY = value; OnPropertyChanged(); } } }
    public float? HalfZ { get => _halfZ; set { if (!Same(_halfZ, value)) { _halfZ = value; OnPropertyChanged(); } } }
    public bool? IsTrigger { get => _isTrigger; set { _isTrigger = value; OnPropertyChanged(); } }
    public int? Layer { get => _layer; set { _layer = value; OnPropertyChanged(); } }

    public MSCollider(MSEntity msEntity) : base(msEntity) { Refresh(); }

    protected override bool UpdateMSComponent()
    {
        if (SelectedComponents.Count == 0) return false;
        _shape = AggregateInt(c => (int)c.Shape);
        _halfX = AggregateFloat(c => c.HalfX);
        _halfY = AggregateFloat(c => c.HalfY);
        _halfZ = AggregateFloat(c => c.HalfZ);
        _isTrigger = AggregateBool(c => c.IsTrigger);
        _layer = AggregateInt(c => c.Layer);
        OnPropertyChanged(nameof(Shape)); OnPropertyChanged(nameof(HalfX));
        OnPropertyChanged(nameof(HalfY)); OnPropertyChanged(nameof(HalfZ));
        OnPropertyChanged(nameof(IsTrigger)); OnPropertyChanged(nameof(Layer));
        return true;
    }

    protected override bool UpdateComponents(string propertyName)
    {
        foreach (var c in SelectedComponents)
        {
            switch (propertyName)
            {
                case nameof(Shape): if (_shape.HasValue) c.Shape = (ColliderShape)_shape.Value; break;
                case nameof(HalfX): if (_halfX.HasValue) c.HalfX = _halfX.Value; break;
                case nameof(HalfY): if (_halfY.HasValue) c.HalfY = _halfY.Value; break;
                case nameof(HalfZ): if (_halfZ.HasValue) c.HalfZ = _halfZ.Value; break;
                case nameof(IsTrigger): if (_isTrigger.HasValue) c.IsTrigger = _isTrigger.Value; break;
                case nameof(Layer): if (_layer.HasValue) c.Layer = _layer.Value; break;
            }
        }
        return true;
    }

    private bool? AggregateBool(Func<ColliderComponent, bool> sel)
    {
        bool? v = null;
        foreach (var c in SelectedComponents) { var b = sel(c); v = v == null ? b : (v.Value == b ? v : null); }
        return v;
    }

    private float? AggregateFloat(Func<ColliderComponent, float> sel)
    {
        float? v = null;
        foreach (var c in SelectedComponents) { var f = sel(c); v = v == null ? f : (Same(v, f) ? v : null); }
        return v;
    }

    private int? AggregateInt(Func<ColliderComponent, int> sel)
    {
        int? v = null;
        foreach (var c in SelectedComponents) { var e = sel(c); v = v == null ? e : (v.Value == e ? v : null); }
        return v;
    }
}

/// <summary>RigidBody 组件的多选聚合 VM（最小实现）。</summary>
public class MSRigidBody : MSComponentBase<RigidBodyComponent>
{
    private int? _mode;
    private float? _mass, _restitution, _friction;

    public int? Mode { get => _mode; set { _mode = value; OnPropertyChanged(); } }
    public float? Mass { get => _mass; set { if (!Same(_mass, value)) { _mass = value; OnPropertyChanged(); } } }
    public float? Restitution { get => _restitution; set { if (!Same(_restitution, value)) { _restitution = value; OnPropertyChanged(); } } }
    public float? Friction { get => _friction; set { if (!Same(_friction, value)) { _friction = value; OnPropertyChanged(); } } }

    public MSRigidBody(MSEntity msEntity) : base(msEntity) { Refresh(); }

    protected override bool UpdateMSComponent()
    {
        if (SelectedComponents.Count == 0) return false;
        _mode = AggregateInt(c => (int)c.Mode);
        _mass = AggregateFloat(c => c.Mass);
        _restitution = AggregateFloat(c => c.Restitution);
        _friction = AggregateFloat(c => c.Friction);
        OnPropertyChanged(nameof(Mode)); OnPropertyChanged(nameof(Mass));
        OnPropertyChanged(nameof(Restitution)); OnPropertyChanged(nameof(Friction));
        return true;
    }

    protected override bool UpdateComponents(string propertyName)
    {
        foreach (var c in SelectedComponents)
        {
            switch (propertyName)
            {
                case nameof(Mode): if (_mode.HasValue) c.Mode = (RigidBodyMode)_mode.Value; break;
                case nameof(Mass): if (_mass.HasValue) c.Mass = _mass.Value; break;
                case nameof(Restitution): if (_restitution.HasValue) c.Restitution = _restitution.Value; break;
                case nameof(Friction): if (_friction.HasValue) c.Friction = _friction.Value; break;
            }
        }
        return true;
    }

    private int? AggregateInt(Func<RigidBodyComponent, int> sel)
    {
        int? v = null;
        foreach (var c in SelectedComponents) { var e = sel(c); v = v == null ? e : (v.Value == e ? v : null); }
        return v;
    }

    private float? AggregateFloat(Func<RigidBodyComponent, float> sel)
    {
        float? v = null;
        foreach (var c in SelectedComponents) { var f = sel(c); v = v == null ? f : (Same(v, f) ? v : null); }
        return v;
    }
}

/// <summary>SoftBody 组件的多选聚合 VM（SB3 A02 UI inspector）。</summary>
public class MSSoftBody : MSComponentBase<SoftBodyComponent>
{
    private string? _preset;
    private float? _dampingPerS, _friction, _vertexRadiusM, _gravityFactor;
    private int? _iterations;
    private float? _windX, _windY, _windZ;
    private int? _nx, _ny;
    private float? _widthM, _heightM;
    private int? _restPlane, _fixFlags;
    private int? _fallbackPolicy;

    public string? Preset { get => _preset; set { if (_preset != value) { _preset = value; OnPropertyChanged(); } } }
    public float? DampingPerS { get => _dampingPerS; set { if (!Same(_dampingPerS, value)) { _dampingPerS = value; OnPropertyChanged(); } } }
    public float? Friction { get => _friction; set { if (!Same(_friction, value)) { _friction = value; OnPropertyChanged(); } } }
    public float? VertexRadiusM { get => _vertexRadiusM; set { if (!Same(_vertexRadiusM, value)) { _vertexRadiusM = value; OnPropertyChanged(); } } }
    public float? GravityFactor { get => _gravityFactor; set { if (!Same(_gravityFactor, value)) { _gravityFactor = value; OnPropertyChanged(); } } }
    public int? Iterations { get => _iterations; set { if (_iterations != value) { _iterations = value; OnPropertyChanged(); } } }
    public float? WindWorldMpsX { get => _windX; set { if (!Same(_windX, value)) { _windX = value; OnPropertyChanged(); } } }
    public float? WindWorldMpsY { get => _windY; set { if (!Same(_windY, value)) { _windY = value; OnPropertyChanged(); } } }
    public float? WindWorldMpsZ { get => _windZ; set { if (!Same(_windZ, value)) { _windZ = value; OnPropertyChanged(); } } }
    public int? Nx { get => _nx; set { if (_nx != value) { _nx = value; OnPropertyChanged(); } } }
    public int? Ny { get => _ny; set { if (_ny != value) { _ny = value; OnPropertyChanged(); } } }
    public float? WidthM { get => _widthM; set { if (!Same(_widthM, value)) { _widthM = value; OnPropertyChanged(); } } }
    public float? HeightM { get => _heightM; set { if (!Same(_heightM, value)) { _heightM = value; OnPropertyChanged(); } } }
    public int? RestPlane { get => _restPlane; set { if (_restPlane != value) { _restPlane = value; OnPropertyChanged(); } } }
    public int? FixFlags { get => _fixFlags; set { if (_fixFlags != value) { _fixFlags = value; OnPropertyChanged(); } } }
    /// <summary>A04: 0=strict / 1=static_pose / 2=cached_replay — document/export only.</summary>
    public int? FallbackPolicy { get => _fallbackPolicy; set { if (_fallbackPolicy != value) { _fallbackPolicy = value; OnPropertyChanged(); } } }

    public MSSoftBody(MSEntity msEntity) : base(msEntity) { Refresh(); }

    protected override bool UpdateMSComponent()
    {
        if (SelectedComponents.Count == 0) return false;
        _preset = AggregateString(c => c.Preset);
        _dampingPerS = AggregateFloat(c => c.DampingPerS);
        _friction = AggregateFloat(c => c.Friction);
        _vertexRadiusM = AggregateFloat(c => c.VertexRadiusM);
        _gravityFactor = AggregateFloat(c => c.GravityFactor);
        _iterations = AggregateInt(c => (int)c.Iterations);
        _windX = AggregateFloat(c => c.WindWorldMpsX);
        _windY = AggregateFloat(c => c.WindWorldMpsY);
        _windZ = AggregateFloat(c => c.WindWorldMpsZ);
        _nx = AggregateInt(c => (int)c.Nx);
        _ny = AggregateInt(c => (int)c.Ny);
        _widthM = AggregateFloat(c => c.WidthM);
        _heightM = AggregateFloat(c => c.HeightM);
        _restPlane = AggregateInt(c => (int)c.RestPlane);
        _fixFlags = AggregateInt(c => (int)c.FixFlags);
        _fallbackPolicy = AggregateInt(c => (int)c.FallbackPolicy);
        OnPropertyChanged(nameof(Preset));
        OnPropertyChanged(nameof(DampingPerS)); OnPropertyChanged(nameof(Friction));
        OnPropertyChanged(nameof(VertexRadiusM)); OnPropertyChanged(nameof(GravityFactor));
        OnPropertyChanged(nameof(Iterations));
        OnPropertyChanged(nameof(WindWorldMpsX)); OnPropertyChanged(nameof(WindWorldMpsY)); OnPropertyChanged(nameof(WindWorldMpsZ));
        OnPropertyChanged(nameof(Nx)); OnPropertyChanged(nameof(Ny));
        OnPropertyChanged(nameof(WidthM)); OnPropertyChanged(nameof(HeightM));
        OnPropertyChanged(nameof(RestPlane)); OnPropertyChanged(nameof(FixFlags));
        OnPropertyChanged(nameof(FallbackPolicy));
        return true;
    }

    protected override bool UpdateComponents(string propertyName)
    {
        var rebuild = propertyName is not (
            nameof(WindWorldMpsX) or nameof(WindWorldMpsY) or nameof(WindWorldMpsZ)
            or nameof(FallbackPolicy));
        foreach (var c in SelectedComponents)
        {
            switch (propertyName)
            {
                case nameof(Preset):
                    if (!string.IsNullOrWhiteSpace(_preset))
                    {
                        var templated = SoftBodyComponent.FromPreset(_preset);
                        c.Preset = templated.Preset;
                        c.RestPlane = templated.RestPlane;
                        c.Nx = templated.Nx;
                        c.Ny = templated.Ny;
                        c.WidthM = templated.WidthM;
                        c.HeightM = templated.HeightM;
                        c.FixFlags = templated.FixFlags;
                    }
                    break;
                case nameof(DampingPerS): if (_dampingPerS.HasValue) c.DampingPerS = _dampingPerS.Value; break;
                case nameof(Friction): if (_friction.HasValue) c.Friction = _friction.Value; break;
                case nameof(VertexRadiusM): if (_vertexRadiusM.HasValue) c.VertexRadiusM = _vertexRadiusM.Value; break;
                case nameof(GravityFactor): if (_gravityFactor.HasValue) c.GravityFactor = _gravityFactor.Value; break;
                case nameof(Iterations):
                    if (_iterations.HasValue && _iterations.Value >= 1)
                        c.Iterations = (uint)_iterations.Value;
                    break;
                case nameof(WindWorldMpsX): if (_windX.HasValue) c.WindWorldMpsX = _windX.Value; break;
                case nameof(WindWorldMpsY): if (_windY.HasValue) c.WindWorldMpsY = _windY.Value; break;
                case nameof(WindWorldMpsZ): if (_windZ.HasValue) c.WindWorldMpsZ = _windZ.Value; break;
                case nameof(Nx): if (_nx.HasValue && _nx.Value >= 2) c.Nx = (uint)_nx.Value; break;
                case nameof(Ny): if (_ny.HasValue && _ny.Value >= 2) c.Ny = (uint)_ny.Value; break;
                case nameof(WidthM): if (_widthM.HasValue) c.WidthM = _widthM.Value; break;
                case nameof(HeightM): if (_heightM.HasValue) c.HeightM = _heightM.Value; break;
                case nameof(RestPlane): if (_restPlane.HasValue) c.RestPlane = (uint)_restPlane.Value; break;
                case nameof(FixFlags): if (_fixFlags.HasValue) c.FixFlags = (uint)_fixFlags.Value; break;
                case nameof(FallbackPolicy):
                    if (_fallbackPolicy.HasValue && _fallbackPolicy.Value is >= 0 and <= 2)
                        c.FallbackPolicy = (uint)_fallbackPolicy.Value;
                    break;
            }
            if (rebuild)
                c.ConfigVersion++;
        }
        if (propertyName == nameof(Preset))
            Refresh();
        return true;
    }

    private string? AggregateString(Func<SoftBodyComponent, string> sel)
    {
        string? v = null;
        foreach (var c in SelectedComponents)
        {
            var s = sel(c);
            v = v == null ? s : (string.Equals(v, s, StringComparison.Ordinal) ? v : null);
        }
        return v;
    }

    private float? AggregateFloat(Func<SoftBodyComponent, float> sel)
    {
        float? v = null;
        foreach (var c in SelectedComponents) { var f = sel(c); v = v == null ? f : (Same(v, f) ? v : null); }
        return v;
    }

    private int? AggregateInt(Func<SoftBodyComponent, int> sel)
    {
        int? v = null;
        foreach (var c in SelectedComponents) { var e = sel(c); v = v == null ? e : (v.Value == e ? v : null); }
        return v;
    }
}
