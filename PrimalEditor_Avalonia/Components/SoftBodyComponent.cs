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

    /// <summary>
    /// A04 runtime mode marker when SoftBody is/isn't materialized.
    /// live = realtime soft solve; otherwise explicit fallback (never imply live success).
    /// </summary>
    public static string ResolveRuntimeMode(bool materialized, uint fallbackPolicy) =>
        materialized
            ? "live"
            : fallbackPolicy switch
            {
                1 => "static_pose",
                2 => "cached_replay",
                _ => "strict_failed",
            };

    /// <summary>Bumps when document fields change; synchronizer compares for rematerialize.</summary>
    [JsonPropertyName("ConfigVersion")]
    public uint ConfigVersion { get; set; } = 1;

    public override IMSComponent GetMultiselectionComponent(MSEntity msEntity) =>
        new MSSoftBody(msEntity);

    /// <summary>
    /// A04 topology gate (matches Engine SoftBodyCook / PhysicsSoftLoadClothGridV1).
    /// Returns false with a repair hint; does not mutate the component.
    /// </summary>
    public bool TryValidateTopology(out string reason)
    {
        if (Nx < 2 || Ny < 2)
        {
            reason = $"SoftBody grid topology refused: nx/ny must be ≥ 2 (got {Nx}×{Ny}); raise grid resolution or use hanging_sheet|catch_net preset";
            return false;
        }
        if (!(WidthM > 0f) || !(HeightM > 0f) || !float.IsFinite(WidthM) || !float.IsFinite(HeightM))
        {
            reason = "SoftBody size refused: width_m/height_m must be finite and > 0";
            return false;
        }
        if (!(AreaDensityKgM2 > 0f) || !float.IsFinite(AreaDensityKgM2))
        {
            reason = "SoftBody density refused: area_density_kg_m2 must be finite and > 0";
            return false;
        }
        if (Iterations < 1)
        {
            reason = "SoftBody iterations refused: iterations must be ≥ 1";
            return false;
        }
        reason = string.Empty;
        return true;
    }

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
