using System;
using System.Collections.Generic;
using System.Linq;

namespace PrimalEditor_Avalonia.Components;

public class MSLight : MSComponentBase<LightComponent>
{
    internal sealed record Edit(GameEntity Entity, LightSnapshot Before, LightSnapshot After);
    internal event Action<List<Edit>>? Edited;

    public string IntensityLabel => SelectedComponents.All(l => l.Photometric)
        ? LightType switch
        {
            Components.LightType.Rectangle when LuminanceNits == true => "Luminance (cd/m²)",
            Components.LightType.Rectangle when LuminanceNits == false => "Flux (lm)",
            Components.LightType.Directional => "Intensity (lux)",
            Components.LightType.Point or Components.LightType.Spot => "Flux (lm)",
            _ => "Intensity",
        }
        : "Intensity";
    private LightType? _lightType;
    private float? _intensity, _range, _umbra, _penumbra;
    private float? _colorR, _colorG, _colorB;
    private bool? _castShadow, _twoSided, _luminanceNits, _useEntityMeshAsEmitter;
    private float? _widthMeters, _heightMeters;
    public bool IsRectangle => LightType == Components.LightType.Rectangle;
    public float? WidthMeters { get => _widthMeters; set { if (value is float v && v > 0 && float.IsFinite(v) && !Same(_widthMeters, v)) { _widthMeters = v; OnPropertyChanged(); } } }
    public float? HeightMeters { get => _heightMeters; set { if (value is float v && v > 0 && float.IsFinite(v) && !Same(_heightMeters, v)) { _heightMeters = v; OnPropertyChanged(); } } }
    public bool? UseEntityMeshAsEmitter { get => _useEntityMeshAsEmitter; set { _useEntityMeshAsEmitter = value; OnPropertyChanged(); } }
    public bool? TwoSided { get => _twoSided; set { _twoSided = value; OnPropertyChanged(); } }
    public bool? LuminanceNits { get => _luminanceNits; set { _luminanceNits = value; OnPropertyChanged(); } }

    public LightType? LightType { get => _lightType; set { _lightType = value; OnPropertyChanged(); } }
    public float? Intensity { get => _intensity; set { if (!Same(_intensity, value)) { _intensity = value; OnPropertyChanged(); } } }
    public float? Range { get => _range; set { if (!Same(_range, value)) { _range = value; OnPropertyChanged(); } } }
    public float? InnerHalfAngleDegrees
    {
        get => _umbra;
        set
        {
            if (value is not float angle || !float.IsFinite(angle) || angle < 0f || angle > 90f ||
                SelectedComponents.Exists(light => angle > light.OuterHalfAngleDegrees) || Same(_umbra, angle)) return;
            _umbra = angle;
            OnPropertyChanged();
        }
    }
    public float? OuterHalfAngleDegrees
    {
        get => _penumbra;
        set
        {
            if (value is not float angle || !float.IsFinite(angle) || angle < 0f || angle > 90f ||
                SelectedComponents.Exists(light => angle < light.InnerHalfAngleDegrees) || Same(_penumbra, angle)) return;
            _penumbra = angle;
            OnPropertyChanged();
        }
    }
    public float? ColorR { get => _colorR; set { if (!Same(_colorR, value)) { _colorR = value; OnPropertyChanged(); } } }
    public float? ColorG { get => _colorG; set { if (!Same(_colorG, value)) { _colorG = value; OnPropertyChanged(); } } }
    public float? ColorB { get => _colorB; set { if (!Same(_colorB, value)) { _colorB = value; OnPropertyChanged(); } } }
    public bool? CastShadow { get => _castShadow; set { _castShadow = value; OnPropertyChanged(); } }

    public MSLight(MSEntity msEntity) : base(msEntity) { Refresh(); }

    protected override bool UpdateMSComponent()
    {
        if (SelectedComponents.Count == 0) return false;
        _lightType  = AggregateEnum(l => l.LightType);
        _intensity  = AggregateFloat(l => l.Intensity);
        _range      = AggregateFloat(l => l.Range);
        _umbra      = AggregateFloat(l => l.InnerHalfAngleDegrees);
        _penumbra   = AggregateFloat(l => l.OuterHalfAngleDegrees);
        _colorR     = AggregateFloat(l => l.ColorR);
        _colorG     = AggregateFloat(l => l.ColorG);
        _colorB     = AggregateFloat(l => l.ColorB);
        _widthMeters = AggregateFloat(l => l.WidthMeters);
        _heightMeters = AggregateFloat(l => l.HeightMeters);
        _useEntityMeshAsEmitter = AggregateBool(l => l.UseEntityMeshAsEmitter);
        OnPropertyChanged(nameof(UseEntityMeshAsEmitter));
        _twoSided = AggregateBool(l => l.TwoSided);
        _luminanceNits = AggregateBool(l => l.LuminanceNits);
        OnPropertyChanged(nameof(IsRectangle));
        OnPropertyChanged(nameof(WidthMeters)); OnPropertyChanged(nameof(HeightMeters));
        OnPropertyChanged(nameof(TwoSided)); OnPropertyChanged(nameof(LuminanceNits));
        _castShadow = AggregateBool(l => l.CastShadow);
        OnPropertyChanged(nameof(LightType));
        OnPropertyChanged(nameof(IntensityLabel));
        OnPropertyChanged(nameof(Intensity)); OnPropertyChanged(nameof(Range));
        OnPropertyChanged(nameof(InnerHalfAngleDegrees)); OnPropertyChanged(nameof(OuterHalfAngleDegrees));
        OnPropertyChanged(nameof(ColorR)); OnPropertyChanged(nameof(ColorG)); OnPropertyChanged(nameof(ColorB));
        OnPropertyChanged(nameof(CastShadow));
        return true;
    }

    protected override bool UpdateComponents(string propertyName)
    {
        var edits = new List<Edit>();
        foreach (var entity in MSEntity.SelectedEntities)
        {
            if (entity.GetComponent<LightComponent>() is not { } light) continue;
            var before = LightSnapshot.From(light);
            switch (propertyName)
            {
                case nameof(LightType):    if (_lightType.HasValue) light.LightType = _lightType.Value; break;
                case nameof(Intensity):    if (_intensity.HasValue) light.Intensity = _intensity.Value; break;
                case nameof(Range):        if (_range.HasValue) light.Range = _range.Value; break;
                case nameof(InnerHalfAngleDegrees):   if (_umbra.HasValue) light.InnerHalfAngleDegrees = _umbra.Value; break;
                case nameof(OuterHalfAngleDegrees):if (_penumbra.HasValue) light.OuterHalfAngleDegrees = _penumbra.Value; break;
                case nameof(WidthMeters): if (_widthMeters.HasValue) light.WidthMeters = _widthMeters.Value; break;
                case nameof(HeightMeters): if (_heightMeters.HasValue) light.HeightMeters = _heightMeters.Value; break;
                case nameof(UseEntityMeshAsEmitter): if (_useEntityMeshAsEmitter.HasValue) light.UseEntityMeshAsEmitter = _useEntityMeshAsEmitter.Value; break;
                case nameof(TwoSided): if (_twoSided.HasValue) light.TwoSided = _twoSided.Value; break;
                case nameof(LuminanceNits): if (_luminanceNits.HasValue) light.LuminanceNits = _luminanceNits.Value; break;
                case nameof(ColorR):       if (_colorR.HasValue) light.ColorR = _colorR.Value; break;
                case nameof(ColorG):       if (_colorG.HasValue) light.ColorG = _colorG.Value; break;
                case nameof(ColorB):       if (_colorB.HasValue) light.ColorB = _colorB.Value; break;
                case nameof(CastShadow):   if (_castShadow.HasValue) light.CastShadow = _castShadow.Value; break;
                default: return false;
            }
            var after = LightSnapshot.From(light);
            if (before != after) edits.Add(new Edit(entity, before, after));
        }
        if (edits.Count == 0) return false;
        Edited?.Invoke(edits);
        if (propertyName == nameof(LightType)) OnPropertyChanged(nameof(IsRectangle));
        if (propertyName == nameof(LightType) || propertyName == nameof(LuminanceNits)) OnPropertyChanged(nameof(IntensityLabel));
        return true;
    }

    private float? AggregateFloat(Func<LightComponent, float> sel)
    {
        if (SelectedComponents.Count == 0) return null;
        var first = SelectedComponents[0];
        var v = sel(first);
        foreach (var l in SelectedComponents)
            if (Math.Abs(sel(l) - v) > 1e-4f) return null;
        return v;
    }

    private bool? AggregateBool(Func<LightComponent, bool> sel)
    {
        if (SelectedComponents.Count == 0) return null;
        var first = SelectedComponents[0];
        var v = sel(first);
        foreach (var l in SelectedComponents)
            if (sel(l) != v) return null;
        return v;
    }

    private LightType? AggregateEnum(Func<LightComponent, LightType> sel)
    {
        if (SelectedComponents.Count == 0) return null;
        var first = SelectedComponents[0];
        var v = sel(first);
        foreach (var l in SelectedComponents)
            if (sel(l) != v) return null;
        return v;
    }
}
