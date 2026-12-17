using System;
using System.Text.Json.Serialization;

namespace PrimalEditor_Avalonia.Components;

public enum LightType
{
    Directional,
    Point,
    Spot,
    Rectangle
}

public sealed class LightComponent : Component, IJsonOnDeserializing
{
    private float _intensity = 1f;
    private float _range = 10f;
    private float _widthMeters = 1f;
    private float _heightMeters = 1f;
    private bool _photometric = true;
    public float WidthMeters { get => _widthMeters; set => _widthMeters = Dimension(value); }
    public float HeightMeters { get => _heightMeters; set => _heightMeters = Dimension(value); }
    public bool TwoSided { get; set; }
    public bool LuminanceNits { get; set; }
    public bool UseEntityMeshAsEmitter { get; set; }
    private static float Dimension(float value) => float.IsFinite(value) && value > 0f
        ? value : throw new ArgumentOutOfRangeException(nameof(value), "Rectangle dimensions must be positive finite metres");

    public LightType LightType { get; set; } = LightType.Point;
    public float ColorR { get; set; } = 1f;
    public float ColorG { get; set; } = 1f;
    public float ColorB { get; set; } = 1f;
    public float Intensity { get => _intensity; set => _intensity = value >= 0 ? value : throw new ArgumentOutOfRangeException(nameof(value)); }
    public float Range { get => _range; set => _range = value >= 0 ? value : throw new ArgumentOutOfRangeException(nameof(value)); }
    // Serialized angle fields have always reached the engine as radian half-angles.
    public string ConeAngleUnit => "radian-half-angle";
    public bool Photometric { get => LightType == LightType.Rectangle || _photometric; set => _photometric = value; }
    public float UmbraAngle { get; set; } = 20f * MathF.PI / 180f;
    public float PenumbraAngle { get; set; } = 30f * MathF.PI / 180f;
    [JsonIgnore]
    public float InnerHalfAngleDegrees
    {
        get => UmbraAngle * (180f / MathF.PI);
        set => UmbraAngle = value * (MathF.PI / 180f);
    }
    [JsonIgnore]
    public float OuterHalfAngleDegrees
    {
        get => PenumbraAngle * (180f / MathF.PI);
        set => PenumbraAngle = value * (MathF.PI / 180f);
    }

    void IJsonOnDeserializing.OnDeserializing()
    {
        // V1 scenes omitted these fields and used artistic intensity.
        Photometric = false;
        UmbraAngle = PenumbraAngle = 0f;
    }
    public bool CastShadow { get; set; } = true;

    public override IMSComponent GetMultiselectionComponent(MSEntity msEntity) =>
        new MSLight(msEntity);
}

internal sealed record LightSnapshot
{
    public LightType LightType { get; init; }
    public float ColorR { get; init; }
    public float ColorG { get; init; }
    public float ColorB { get; init; }
    public float Intensity { get; init; }
    public float Range { get; init; }
    public float WidthMeters { get; init; }
    public float HeightMeters { get; init; }
    public bool TwoSided { get; init; }
    public bool LuminanceNits { get; init; }
    public bool UseEntityMeshAsEmitter { get; init; }
    public float UmbraRad { get; init; }
    public float PenumbraRad { get; init; }
    public bool CastShadow { get; init; }
    public bool IsEnabled { get; init; }

    public static LightSnapshot From(LightComponent l) => new()
    {
        LightType = l.LightType,
        ColorR = l.ColorR, ColorG = l.ColorG, ColorB = l.ColorB,
        Intensity = l.Intensity,
        Range = l.Range, WidthMeters = l.WidthMeters, HeightMeters = l.HeightMeters,
        TwoSided = l.TwoSided, LuminanceNits = l.LuminanceNits, UseEntityMeshAsEmitter = l.UseEntityMeshAsEmitter,
        UmbraRad = l.UmbraAngle,
        PenumbraRad = l.PenumbraAngle,
        CastShadow = l.CastShadow,
        IsEnabled = l.IsEnabled,
    };

    public void ApplyTo(LightComponent l)
    {
        l.LightType = LightType;
        l.ColorR = ColorR; l.ColorG = ColorG; l.ColorB = ColorB;
        l.Intensity = Intensity;
        l.Range = Range;
        l.WidthMeters = WidthMeters; l.HeightMeters = HeightMeters;
        l.TwoSided = TwoSided; l.LuminanceNits = LuminanceNits; l.UseEntityMeshAsEmitter = UseEntityMeshAsEmitter;
        l.UmbraAngle = UmbraRad;
        l.PenumbraAngle = PenumbraRad;
        l.CastShadow = CastShadow;
        l.IsEnabled = IsEnabled;
    }
}
