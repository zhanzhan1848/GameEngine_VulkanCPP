using System;
using System.Text.Json.Serialization;

namespace PrimalEditor_Avalonia.Components;

/// <summary>
/// Soft-body document component (SB3). Units: meters, seconds; Y-up.
/// AssetGuid empty + Preset drives in-process cloth grid cook at materialize time.
/// Native soft handle is runtime-only (not persisted).
/// </summary>
public sealed class SoftBodyComponent : Component
{
    public const uint CurrentVersion = 1;

    /// <summary>Component schema version. Unknown future versions keep raw or reject on write.</summary>
    [JsonPropertyName("Version")]
    public uint Version { get; set; } = CurrentVersion;

    /// <summary>Optional cooked soft asset GUID. Empty = use Preset grid cook.</summary>
    [JsonPropertyName("AssetGuid")]
    public Guid AssetGuid { get; set; } = Guid.Empty;

    /// <summary>hanging_sheet | catch_net | custom</summary>
    [JsonPropertyName("Preset")]
    public string Preset { get; set; } = "hanging_sheet";

    /// <summary>bit0 = cloth (only mode in SB3).</summary>
    [JsonPropertyName("Mode")]
    public uint Mode { get; set; } = 1;

    [JsonPropertyName("DampingPerS")]
    public float DampingPerS { get; set; } = 0.1f;

    [JsonPropertyName("Friction")]
    public float Friction { get; set; } = 0.2f;

    [JsonPropertyName("VertexRadiusM")]
    public float VertexRadiusM { get; set; } = 0.005f;

    [JsonPropertyName("GravityFactor")]
    public float GravityFactor { get; set; } = 1f;

    [JsonPropertyName("Iterations")]
    public uint Iterations { get; set; } = 5;

    [JsonPropertyName("WindWorldMpsX")]
    public float WindWorldMpsX { get; set; }

    [JsonPropertyName("WindWorldMpsY")]
    public float WindWorldMpsY { get; set; }

    [JsonPropertyName("WindWorldMpsZ")]
    public float WindWorldMpsZ { get; set; }

    [JsonPropertyName("Nx")]
    public uint Nx { get; set; } = 9;

    [JsonPropertyName("Ny")]
    public uint Ny { get; set; } = 9;

    [JsonPropertyName("WidthM")]
    public float WidthM { get; set; } = 0.8f;

    [JsonPropertyName("HeightM")]
    public float HeightM { get; set; } = 0.8f;

    [JsonPropertyName("AreaDensityKgM2")]
    public float AreaDensityKgM2 { get; set; } = 0.3f;

    /// <summary>0=XY hanging, 1=XZ net.</summary>
    [JsonPropertyName("RestPlane")]
    public uint RestPlane { get; set; }

    /// <summary>bit0 = fix top/far edge row.</summary>
    [JsonPropertyName("FixFlags")]
    public uint FixFlags { get; set; } = 1;

    /// <summary>0=strict fail, 1=static pose, 2=cached replay when soft unavailable.</summary>
    [JsonPropertyName("FallbackPolicy")]
    public uint FallbackPolicy { get; set; }

    /// <summary>Bumps when document fields change; synchronizer compares for rematerialize.</summary>
    [JsonPropertyName("ConfigVersion")]
    public uint ConfigVersion { get; set; } = 1;

    public override IMSComponent GetMultiselectionComponent(MSEntity msEntity) =>
        throw new NotSupportedException("SoftBody multi-selection is not yet implemented.");

    public static SoftBodyComponent FromPreset(string preset)
    {
        var c = new SoftBodyComponent();
        if (string.Equals(preset, "catch_net", StringComparison.OrdinalIgnoreCase))
        {
            c.Preset = "catch_net";
            c.RestPlane = 1;
            c.Nx = 11;
            c.Ny = 11;
            c.WidthM = 1.2f;
            c.HeightM = 1.2f;
            c.FixFlags = 1;
        }
        else if (string.Equals(preset, "hanging_sheet", StringComparison.OrdinalIgnoreCase)
                 || string.IsNullOrWhiteSpace(preset))
        {
            c.Preset = "hanging_sheet";
            c.RestPlane = 0;
            c.FixFlags = 1;
        }
        else if (string.Equals(preset, "custom", StringComparison.OrdinalIgnoreCase))
        {
            c.Preset = "custom";
        }
        else
        {
            throw new ArgumentOutOfRangeException(nameof(preset), preset,
                "preset must be hanging_sheet|catch_net|custom");
        }
        return c;
    }
}
