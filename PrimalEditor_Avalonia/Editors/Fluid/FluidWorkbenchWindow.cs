using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Layout;
using Avalonia.Platform.Storage;
using PrimalEditor_Avalonia.Common;

namespace PrimalEditor_Avalonia.Editors.Fluid;

/// <summary>Small project-side workbench for running, caching, and inspecting fluid frames.</summary>
public sealed partial class FluidWorkbenchWindow : Window
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        WriteIndented = true,
    };

    private readonly ComboBox _backend = new() { ItemsSource = new[] { "cpu", "gpu" }, SelectedIndex = 0, MinWidth = 76 };
    private FluidCase _caseTemplate = NewDemoCase();
    private readonly TextBlock _presetDescription = new() { TextWrapping = Avalonia.Media.TextWrapping.Wrap };
    private readonly ComboBox _preset = new() { ItemsSource = new[] { "explosion", "pour", "dam-break", "fountain", "coupled", "smoke", "float", "ocean", "points", "grid" }, SelectedIndex = 0, MinWidth = 130 };
    private readonly TextBox _cachePath = new() { PlaceholderText = "Optional .pcache or .pgrid path", MinWidth = 270 };
    private readonly TextBox _frame = new() { Text = "0", Width = 72 };
    private readonly TextBox _fps = new() { Text = "30", Width = 72 };
    private readonly TextBox _metersPerUnit = new() { Text = "1", Width = 72 };
    private readonly ComboBox _upAxis = new() { ItemsSource = new[] { "Y", "Z" }, SelectedIndex = 0, MinWidth = 72 };
    private readonly CheckBox _obstacle = new() { Content = "Obstacle" };
    private readonly TextBox _densityRatio = new() { Text = "0.5", Width = 72 };
    private readonly TextBox _smokeTimeScale = new() { Text = "1", Width = 72 };
    private readonly TextBox _waterTimeScale = new() { Text = "1", Width = 72 };
    private static readonly string[] SmokeStyles = { "mushroom", "trail-burst", "cluster-bloom" };
    private readonly ComboBox _smokeStyle = new() { ItemsSource = SmokeStyles, SelectedIndex = 0, MinWidth = 120 };
    private StackPanel _smokeStyleRow = null!;
    private readonly TextBox _smokeExtinction = new() { Text = "22", Width = 72 };
    private readonly ComboBox _liquidLayout = new() { ItemsSource = new[] { "drop-impact", "block" }, MinWidth = 105 };
    private readonly TextBox _particleSpacing = new() { Width = 66 };
    private readonly TextBox _surfaceCellSize = new() { Width = 66 };
    private StackPanel _waterControls = null!;
    private readonly TextBox _liquidBlockSize = new() { Text = "12", Width = 48 };
    private readonly TextBox _flow = new() { Text = "0.15", Width = 88 };
    private readonly TextBox _fieldName = new() { PlaceholderText = "Field name", Width = 130 };
    private readonly TextBox _fieldUnit = new() { PlaceholderText = "Field unit", Width = 100 };
    private readonly TextBlock _status = new() { Text = "Choose a preset or cache, then run a frame.", TextWrapping = Avalonia.Media.TextWrapping.Wrap };
    private readonly ListBox _preview = new() { MinHeight = 250 };
    private readonly FluidPointProjection _projection = new() { Height = 220 };
    private readonly TextBlock _previewTitle = new() { Text = "Point projection (X/Z)", FontSize = 16, FontWeight = Avalonia.Media.FontWeight.Medium };
    private readonly Stack<string> _undo = new();
    private readonly Stack<string> _redo = new();
    private readonly object _playerRatesLock = new();
    private string? _casePath;
    private string? _activePlayerRatesPath;
    private Process? _process;
    private bool _closing;
    private bool _busy;
    private bool _applyingCase;
    private bool _cancelRequested;
    private readonly TextBlock _timeScaleDescription = new()
    {
        Text = "Adjust smoke and water speeds independently during Play. Set either speed to 0× to pause that simulation.",
        TextWrapping = Avalonia.Media.TextWrapping.Wrap,
    };
    private string _lastCaseSnapshot = "";
    private string _caseId = Guid.NewGuid().ToString("N");

    public FluidWorkbenchWindow()
    {
        Title = "Fluid Workbench";
        Width = 960;
        Height = 720;
        MinWidth = 700;
        MinHeight = 540;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        Content = BuildLayout();
        ApplyCase(_caseTemplate);
        HookChangeTracking();
        UpdatePresetControls();
        Closed += (_, _) =>
        {
            _closing = true;
            StopProcess();
        };
    }

    private Control BuildLayout()
    {
        var root = new StackPanel { Spacing = 10, Margin = new Thickness(16) };
        root.Children.Add(new TextBlock
        {
            Text = "Fluid workbench",
            FontSize = 22,
            FontWeight = Avalonia.Media.FontWeight.SemiBold,
        });
        root.Children.Add(Row(Label("Preset"), _preset, Label("Solver"), _backend, Button("Reset", (_, _) => ResetCase())));
        _smokeStyleRow = Row(Label("Explosion style"), _smokeStyle);
        root.Children.Add(_smokeStyleRow);
        root.Children.Add(_presetDescription);
        root.Children.Add(Row(Label("Cache"), _cachePath, Button("Choose…", async (_, _) => await ChooseCacheAsync()), Button("Import file…", async (_, _) => await ImportFileAsync())));
        root.Children.Add(Row(Label("Frame"), _frame, Label("FPS"), _fps, Label("Up axis"), _upAxis, _obstacle));
        root.Children.Add(Row(Label("Meters / unit"), _metersPerUnit, Label("Density ratio"), _densityRatio,
            Label("Flow X m/s"), _flow));
        root.Children.Add(Row(Label("Smoke extinction (m²/kg)"), _smokeExtinction,
            Label("Water samples per edge"), _liquidBlockSize));
        root.Children.Add(Row(Label("Smoke simulation speed (×)"), _smokeTimeScale,
            Label("Water simulation speed (×)"), _waterTimeScale));
        root.Children.Add(_timeScaleDescription);
        _waterControls = Row(Label("Water source"), _liquidLayout, Label("Particle spacing (m)"), _particleSpacing,
            Label("Mesh cell (m)"), _surfaceCellSize);
        root.Children.Add(_waterControls);
        root.Children.Add(Row(Label("Grid field"), _fieldName, Label("Unit"), _fieldUnit));

        var fileActions = Row(
            Button("Open case…", async (_, _) => await OpenCaseAsync()),
            Button("Save case", async (_, _) => await SaveCaseAsync()),
            Button("Save As…", async (_, _) => await SaveCaseAsAsync()),
            Button("Undo", (_, _) => Undo()),
            Button("Redo", (_, _) => Redo()));
        root.Children.Add(fileActions);

        var runActions = Row(
            Button("Play in engine", async (_, _) => await RunAsync(bake: false, player: true)),
            Button("Run frame", async (_, _) => await RunAsync(bake: false)),
            Button("Bake frame…", async (_, _) => await RunAsync(bake: true)),
            Button("Cancel", (_, _) => StopProcess()));
        root.Children.Add(runActions);
        root.Children.Add(_status);
        root.Children.Add(_previewTitle);
        root.Children.Add(_projection);
        root.Children.Add(new TextBlock { Text = "Frame data", FontSize = 16, FontWeight = Avalonia.Media.FontWeight.Medium });
        root.Children.Add(_preview);
        return new ScrollViewer { Content = root };
    }

    private static TextBlock Label(string text) => new() { Text = text, VerticalAlignment = VerticalAlignment.Center };

    private static StackPanel Row(params Control[] controls)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8, VerticalAlignment = VerticalAlignment.Center };
        foreach (var control in controls)
        {
            if (control is TextBlock label) label.Margin = new Thickness(8, 0, 0, 0);
            row.Children.Add(control);
        }
        return row;
    }

    private static Button Button(string title, EventHandler<Avalonia.Interactivity.RoutedEventArgs> handler)
    {
        var button = new Button { Content = title, MinWidth = 82 };
        button.Click += handler;
        return button;
    }

    private FluidCase CaptureCase() => _caseTemplate with
    {
        SchemaVersion = 1,
        Id = _caseId,
        SolverBackend = _backend.SelectedItem?.ToString() ?? "cpu",
        Preset = _preset.SelectedItem?.ToString() ?? "explosion",
        SmokeStyle = _smokeStyle.SelectedItem as string ?? SmokeStyles[0],
        Fps = ParseFloat(_fps.Text, 30),
        Cache = _cachePath.Text?.Trim() ?? "",
        UpAxis = _upAxis.SelectedItem?.ToString() ?? "Y",
        MetersPerUnit = ParseFloat(_metersPerUnit.Text, 1),
        Obstacle = _obstacle.IsChecked == true,
        LiquidSeedLayout = _liquidLayout.SelectedItem as string ?? _caseTemplate.LiquidSeedLayout,
        LiquidParticleSpacingMeters = ParseFloat(_particleSpacing.Text, _caseTemplate.LiquidParticleSpacingMeters),
        LiquidSurfaceCellSizeMeters = ParseFloat(_surfaceCellSize.Text, _caseTemplate.LiquidSurfaceCellSizeMeters),
        LiquidBlockSize = int.TryParse(_liquidBlockSize.Text, out var side) ? side : 3,
        DensityRatio = ParseFloat(_densityRatio.Text, 0.5f),
        SmokeExtinctionM2PerKg = ParseFloat(_smokeExtinction.Text, 8),
        SmokeTimeScale = ParseFloat(_smokeTimeScale.Text, 1),
        WaterTimeScale = ParseFloat(_waterTimeScale.Text, 1),
        FlowMetersPerSecond = ParseFloat(_flow.Text, 0.15f),
        FieldName = _fieldName.Text?.Trim() ?? "",
        FieldUnit = _fieldUnit.Text?.Trim() ?? "",
    };

    private void ApplyCase(FluidCase value)
    {
        _applyingCase = true;
        _caseId = value.Id;
        _caseTemplate = value;
        _backend.SelectedItem = value.SolverBackend;
        _preset.SelectedItem = value.Preset;
        _smokeStyle.SelectedItem = value.SmokeStyle;
        _fps.Text = value.Fps.ToString("G", CultureInfo.InvariantCulture);
        _cachePath.Text = value.Cache;
        _upAxis.SelectedItem = value.UpAxis;
        _metersPerUnit.Text = value.MetersPerUnit.ToString("G", CultureInfo.InvariantCulture);
        _obstacle.IsChecked = value.Obstacle;
        _liquidLayout.SelectedItem = value.LiquidSeedLayout;
        _particleSpacing.Text = value.LiquidParticleSpacingMeters.ToString("G", CultureInfo.InvariantCulture);
        _surfaceCellSize.Text = value.LiquidSurfaceCellSizeMeters.ToString("G", CultureInfo.InvariantCulture);
        _liquidBlockSize.Text = value.LiquidBlockSize.ToString(CultureInfo.InvariantCulture);
        _densityRatio.Text = value.DensityRatio.ToString("G", CultureInfo.InvariantCulture);
        _smokeExtinction.Text = value.SmokeExtinctionM2PerKg.ToString("G", CultureInfo.InvariantCulture);
        _smokeTimeScale.Text = value.SmokeTimeScale.ToString("G", CultureInfo.InvariantCulture);
        _waterTimeScale.Text = value.WaterTimeScale.ToString("G", CultureInfo.InvariantCulture);
        _flow.Text = value.FlowMetersPerSecond.ToString("G", CultureInfo.InvariantCulture);
        _fieldName.Text = value.FieldName;
        _fieldUnit.Text = value.FieldUnit;
        _applyingCase = false;
        _lastCaseSnapshot = JsonSerializer.Serialize(CaptureCase(), JsonOptions);
        UpdateActivePlayerRates();
    }

    private void HookChangeTracking()
    {
        _lastCaseSnapshot = JsonSerializer.Serialize(CaptureCase(), JsonOptions);
        foreach (var text in new[] { _cachePath, _fps, _metersPerUnit, _densityRatio, _flow, _smokeExtinction, _smokeTimeScale, _waterTimeScale, _liquidBlockSize, _particleSpacing, _surfaceCellSize, _fieldName, _fieldUnit })
            text.TextChanged += (_, _) => TrackConfigurationChange();
        _smokeTimeScale.TextChanged += (_, _) => UpdateActivePlayerRates();
        _waterTimeScale.TextChanged += (_, _) => UpdateActivePlayerRates();
        _smokeStyle.SelectionChanged += (_, _) => { UpdatePresetControls(); TrackConfigurationChange(); };
        _liquidLayout.SelectionChanged += (_, _) => { UpdatePresetControls(); TrackConfigurationChange(); };
        _backend.SelectionChanged += (_, _) => TrackConfigurationChange();
        _preset.SelectionChanged += (_, _) => { UpdatePresetControls(); TrackConfigurationChange(); };
        _upAxis.SelectionChanged += (_, _) => TrackConfigurationChange();
        _obstacle.PropertyChanged += (_, e) =>
        {
            if (e.Property == CheckBox.IsCheckedProperty) TrackConfigurationChange();
        };
    }

    private void UpdatePresetControls()
    {
        var preset = _preset.SelectedItem as string;
        _presetDescription.Text = preset switch
        {
            "explosion" => (_smokeStyle.SelectedItem as string) switch
            {
                "trail-burst" => "Smoke trails fan out before a central plume blooms.",
                "cluster-bloom" => "Offset puffs bloom in sequence and rise together.",
                _ => "A smoke column rises and rolls outward into a mushroom cap."
            },
            "pour" => "Liquid release · Play in engine to see the reconstructed surface. Bake frame can export its triangle mesh.",
            "fountain" => "A recirculating jet of water. Bake frame exports the water surface.",
            "coupled" => "A floating sphere exchanges momentum with the surrounding water.",
            "smoke" => "Particle smoke reference · Choose explosion for the 3D density-field example.",
            _ => null
        };
        _presetDescription.IsVisible = _presetDescription.Text != null;
        var cached = preset is "points" or "grid";
        if (!_applyingCase && preset == "smoke" && _smokeExtinction.Text == "22") _smokeExtinction.Text = "8";
        if (!_applyingCase && preset == "explosion" && _smokeExtinction.Text == "8") _smokeExtinction.Text = "22";
        _backend.IsEnabled = !cached && preset != "float";
        if (!_backend.IsEnabled) _backend.SelectedItem = "cpu";
        _obstacle.IsEnabled = preset is "smoke" or "pour";
        _upAxis.IsEnabled = _metersPerUnit.IsEnabled = _cachePath.IsEnabled = cached;
        _fieldName.IsEnabled = _fieldUnit.IsEnabled = preset == "grid";
        _densityRatio.IsEnabled = preset is "float" or "coupled";
        _flow.IsEnabled = preset == "ocean";
        _smokeExtinction.IsEnabled = preset is "smoke" or "explosion";
        _smokeStyleRow.IsVisible = preset == "explosion";
        _waterControls.IsVisible = preset == "pour";
        _liquidBlockSize.IsEnabled = preset == "pour" && _liquidLayout.SelectedItem as string == "block";
    }

    private void TrackConfigurationChange()
    {
        if (_applyingCase) return;
        var current = JsonSerializer.Serialize(CaptureCase(), JsonOptions);
        if (current == _lastCaseSnapshot) return;
        _undo.Push(_lastCaseSnapshot);
        _redo.Clear();
        _lastCaseSnapshot = current;
    }

    private void RecordUndo()
    {
        _undo.Push(_lastCaseSnapshot);
        _redo.Clear();
    }

    private void Undo()
    {
        if (_undo.Count == 0) return;
        _redo.Push(JsonSerializer.Serialize(CaptureCase(), JsonOptions));
        ApplyCase(JsonSerializer.Deserialize<FluidCase>(_undo.Pop(), JsonOptions) ?? new FluidCase());
        _status.Text = "Configuration change undone.";
    }

    private void Redo()
    {
        if (_redo.Count == 0) return;
        _undo.Push(JsonSerializer.Serialize(CaptureCase(), JsonOptions));
        ApplyCase(JsonSerializer.Deserialize<FluidCase>(_redo.Pop(), JsonOptions) ?? new FluidCase());
        _status.Text = "Configuration change restored.";
    }

    private void ResetCase()
    {
        RecordUndo();
        ApplyCase(NewDemoCase());
        _preview.ItemsSource = null;
        _previewTitle.Text = "Point projection (X/Z)";
        _projection.SetSlice(Array.Empty<double>(), 0);
        _projection.Points = Array.Empty<double[]>();
        _projection.InvalidateVisual();
        _status.Text = "Case settings reset.";
    }

    private async Task ChooseCacheAsync()
    {
        var top = TopLevel.GetTopLevel(this);
        if (top?.StorageProvider == null) return;
        var files = await top.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "Choose fluid cache",
            AllowMultiple = false,
            FileTypeFilter = new[]
            {
                new FilePickerFileType("Fluid cache") { Patterns = new[] { "*.pcache", "*.pgrid" } },
                new FilePickerFileType("All files") { Patterns = new[] { "*" } },
            },
        });
        if (files.Count == 0) return;
        _cachePath.Text = files[0].Path.LocalPath;
        _preset.SelectedItem = Path.GetExtension(_cachePath.Text).Equals(".pgrid", StringComparison.OrdinalIgnoreCase) ? "grid" : "points";
        _status.Text = "Cache selected. Save the case to keep its path.";
    }

    private async Task OpenCaseAsync()
    {
        var top = TopLevel.GetTopLevel(this);
        if (top?.StorageProvider == null) return;
        var files = await top.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "Open fluid case",
            AllowMultiple = false,
            FileTypeFilter = new[] { new FilePickerFileType("Fluid case") { Patterns = new[] { "*.fluid" } } },
        });
        if (files.Count == 0) return;
        try
        {
            LoadCaseFromPath(files[0].Path.LocalPath);
        }
        catch (Exception ex)
        {
            _status.Text = $"Could not open case: {ex.Message}";
        }
    }

    /// <summary>Loads a case through the same file path used by the Open case dialog.</summary>
    internal void LoadCaseFromPath(string path)
    {
        var fullPath = Path.GetFullPath(path);
        var value = JsonSerializer.Deserialize<FluidCase>(File.ReadAllText(fullPath), JsonOptions);
        if (value is null || value.SchemaVersion != 1) throw new InvalidDataException("Unsupported fluid case schema.");

        if (string.IsNullOrWhiteSpace(value.Id)) value.Id = Guid.NewGuid().ToString("N");
        if (value.SolverBackend is not ("cpu" or "gpu") || value.Preset is not ("smoke" or "explosion" or "pour" or "dam-break" or "fountain" or "coupled" or "float" or "ocean" or "points" or "grid"))
            throw new InvalidDataException("Unknown preset or solver backend.");
        if (!SmokeStyles.Contains(value.SmokeStyle, StringComparer.Ordinal))
            throw new InvalidDataException("Unknown explosion style.");
        if (!string.IsNullOrWhiteSpace(value.Cache) && !Path.IsPathRooted(value.Cache))
            value.Cache = Path.GetFullPath(Path.Combine(Path.GetDirectoryName(fullPath)!, value.Cache));
        RecordUndo();
        _casePath = fullPath;
        ApplyCase(value);
        _status.Text = $"Opened {Path.GetFileName(fullPath)}.";
    }

    private async Task SaveCaseAsync()
    {
        try
        {
            if (string.IsNullOrWhiteSpace(_casePath))
            {
                await SaveCaseAsAsync();
                return;
            }
            SaveCaseToPath(_casePath);
        }
        catch (Exception ex) { _status.Text = $"Could not save case: {ex.Message}"; }
    }

    private async Task SaveCaseAsAsync()
    {
        try
        {
            var top = TopLevel.GetTopLevel(this);
            if (top?.StorageProvider == null) return;
            var file = await top.StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = "Save fluid case as",
                SuggestedFileName = string.IsNullOrWhiteSpace(_casePath) ? "fluid-case.fluid" : Path.GetFileName(_casePath),
                FileTypeChoices = new[] { new FilePickerFileType("Fluid case") { Patterns = new[] { "*.fluid" } } },
            });
            if (file == null) return;
            SaveCaseToPath(file.Path.LocalPath);
        }
        catch (Exception ex) { _status.Text = $"Could not save case: {ex.Message}"; }
    }

    /// <summary>Saves through the same atomic file writer used by Save case and Save As.</summary>
    internal void SaveCaseToPath(string path)
    {
        if (string.IsNullOrWhiteSpace(path)) throw new InvalidOperationException("Choose a case file first.");
        var targetPath = Path.GetFullPath(path);
        var targetDirectory = Path.GetDirectoryName(targetPath)!;
        var value = CaptureValidatedCase();
        if (!string.IsNullOrWhiteSpace(value.Cache))
        {
            // Relative paths in an open document resolve against its current location.
            // For a first save, resolve them against the chosen document directory.
            var sourceDirectory = string.IsNullOrWhiteSpace(_casePath)
                ? targetDirectory
                : Path.GetDirectoryName(Path.GetFullPath(_casePath))!;
            var cachePath = Path.GetFullPath(Path.IsPathRooted(value.Cache)
                ? value.Cache
                : Path.Combine(sourceDirectory, value.Cache));
            value.Cache = Path.GetRelativePath(targetDirectory, cachePath);
        }
        var temporary = targetPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temporary, JsonSerializer.Serialize(value, JsonOptions));
            File.Move(temporary, targetPath, overwrite: true);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
        _casePath = targetPath;
        if (!string.IsNullOrWhiteSpace(value.Cache))
        {
            _applyingCase = true;
            _cachePath.Text = Path.GetFullPath(Path.Combine(targetDirectory, value.Cache));
            _applyingCase = false;
        }
        _lastCaseSnapshot = JsonSerializer.Serialize(CaptureCase(), JsonOptions);
        _status.Text = $"Saved {Path.GetFileName(targetPath)}.";
    }

    private async Task RunAsync(bool bake, bool player = false)
    {
        if (_busy) return;
        if (!int.TryParse(_frame.Text, NumberStyles.Integer, CultureInfo.InvariantCulture, out var frame) || frame < 0)
        {
            _status.Text = "Enter a frame number greater than or equal to zero.";
            return;
        }
        FluidCase runCase;
        try { runCase = CaptureValidatedCase(); }
        catch (Exception ex) { _status.Text = $"Invalid fluid case: {ex.Message}"; return; }
        if (player && runCase.Preset == "grid")
        {
            _status.Text = "Use Run frame to inspect this grid slice at frame 0.";
            return;
        }
        var root = RuntimeLauncher.ResolveRepoRoot();
        if (root == null || !TryFindTool(root, player ? "PrimalPlayer" : "primal-engine", out var executable))
        {
            _status.Text = $"Build {(player ? "PrimalPlayer" : "primal-engine")} to run this case.";
            return;
        }
        string? outputCache = null;
        if (bake)
        {
            var top = TopLevel.GetTopLevel(this);
            if (top?.StorageProvider == null) return;
            var format = runCase.Preset switch { "explosion" => "pgrid", "pour" or "dam-break" or "fountain" or "coupled" => "obj", _ => "pcache" };
            var types = new List<FilePickerFileType>();
            if (format == "obj") types.Add(new FilePickerFileType("Water surface mesh") { Patterns = new[] { "*.obj" } });
            if (format == "pgrid") types.Add(new FilePickerFileType("Smoke density grid") { Patterns = new[] { "*.pgrid" } });
            else if (runCase.Preset != "fountain") types.Add(new FilePickerFileType("Point cache") { Patterns = new[] { "*.pcache" } });
            var output = await top.StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = "Bake fluid frame",
                SuggestedFileName = $"fluid-{frame:D4}.{format}",
                FileTypeChoices = types,
            });
            if (output == null) return;
            outputCache = output.Path.LocalPath;
        }

        try
        {
            _busy = true;
            _cancelRequested = false;
            _status.Text = player ? $"Playing {runCase.Preset} in PrimalPlayer…" : $"Running frame {frame}…";
            var (stdout, stderr, exitCode) = await ExecuteCaseAsync(executable, root, runCase, frame, outputCache, player);
            if (_closing) return;
            if (_cancelRequested) { _status.Text = "Fluid task cancelled."; return; }
            if (exitCode != 0)
            {
                _status.Text = ErrorText(stdout, stderr, exitCode);
                return;
            }
            if (player) { _status.Text = "Player closed."; return; }
            var resultShown = ShowResult(stdout, outputCache);
            if (outputCache != null && resultShown && Path.GetExtension(outputCache).Equals(".pcache", StringComparison.OrdinalIgnoreCase))
            {
                var replay = CopyCase(runCase);
                replay.Preset = "points";
                replay.Cache = outputCache;
                replay.UpAxis = "Y";
                replay.MetersPerUnit = 1f;
                _status.Text = "Frame baked. Replaying the baked cache in meters/Y-up…";
                var (replayStdout, replayStderr, replayExit) = await ExecuteCaseAsync(executable, root, replay, frame, null);
                if (_closing) return;
                if (replayExit != 0)
                {
                    _status.Text = "Bake succeeded, but cache replay failed: " + ErrorText(replayStdout, replayStderr, replayExit);
                    return;
                }
                var matches = ReplayMatches(stdout, replayStdout, out var compared);
                ShowResult(replayStdout, outputCache);
                _status.Text = matches
                    ? $"Bake/replay verified: {compared} points match at frame {frame}."
                    : $"Bake completed, but replay differs from the baked frame ({compared} points compared).";
            }
        }
        catch (Exception ex)
        {
            if (!_closing) _status.Text = $"Fluid task failed: {ex.Message}";
        }
        finally { _busy = false; }
    }

    private FluidCase CaptureValidatedCase()
    {
        var value = CaptureCase();
        var imported = value.Preset is "points" or "grid";
        if (!TryParsePositive(_fps.Text, out var fps) ||
            (!imported && (fps != MathF.Truncate(fps) || fps < 1 || fps > 120 || 120 % (int)fps != 0)) ||
            !TryParsePositive(_metersPerUnit.Text, out var metersPerUnit) ||
            !TryParsePositive(_densityRatio.Text, out var densityRatio) || densityRatio >= 1 ||
            !TryParseFiniteFloat(_flow.Text, out var flow) || Math.Abs(flow) > 10f)
            throw new InvalidDataException("FPS must divide 120 Hz, unit scale and density must be in range, and flow must be within ±10 m/s.");
        if (!TryParseFiniteFloat(_smokeExtinction.Text, out var extinction) || extinction < 0)
            throw new InvalidDataException("Smoke extinction must be a finite nonnegative number in m²/kg.");
        value.SmokeExtinctionM2PerKg = extinction;
        if (!TryParseTimeScale(_smokeTimeScale.Text, out var smokeTimeScale))
            throw new InvalidDataException("Smoke simulation speed must be a finite number from 0 to 4; 0 pauses smoke simulation.");
        if (!TryParseTimeScale(_waterTimeScale.Text, out var waterTimeScale))
            throw new InvalidDataException("Water simulation speed must be a finite number from 0 to 4; 0 pauses water simulation.");
        value.SmokeTimeScale = smokeTimeScale;
        value.WaterTimeScale = waterTimeScale;
        if (value.Preset == "pour" && (!int.TryParse(_liquidBlockSize.Text, out var size) || size < 2 || size > 12))
            throw new InvalidDataException("Water samples per edge must be an integer from 2 to 12.");
        if (value.Preset == "pour")
        {
            if (!TryParseFiniteFloat(_particleSpacing.Text, out var spacing) || spacing < 0.015f || spacing > 0.2f)
                throw new InvalidDataException("Particle spacing must be between 0.015 and 0.2 m.");
            if (!TryParseFiniteFloat(_surfaceCellSize.Text, out var cell) || cell < 0.005f ||
                cell > 0.2f || cell >= value.LiquidSurfaceSupportRadiusMeters)
                throw new InvalidDataException("Mesh cell size must be 0.005 to 0.2 m and smaller than the surface support radius.");
        }
        value.Fps = fps;
        value.MetersPerUnit = imported ? metersPerUnit : 1;
        if (!imported) value.UpAxis = "Y";
        value.DensityRatio = densityRatio;
        value.FlowMetersPerSecond = flow;
        if (value.Preset == "grid" && (string.IsNullOrWhiteSpace(value.FieldName) || string.IsNullOrWhiteSpace(value.FieldUnit)))
            throw new InvalidDataException("Grid cases require both a field name and field unit.");
        return value;
    }

    private async Task<(string Stdout, string Stderr, int ExitCode)> ExecuteCaseAsync(
        string executable, string root, FluidCase sourceCase, int frame, string? outputCache, bool player = false)
    {
        var value = CopyCase(sourceCase);
        if (!string.IsNullOrWhiteSpace(value.Cache))
        {
            var baseDirectory = string.IsNullOrWhiteSpace(_casePath)
                ? Environment.CurrentDirectory
                : Path.GetDirectoryName(_casePath)!;
            value.Cache = Path.GetFullPath(Path.IsPathRooted(value.Cache)
                ? value.Cache : Path.Combine(baseDirectory, value.Cache));
        }
        var temporaryCase = Path.Combine(Path.GetTempPath(), $"primal-fluid-{Guid.NewGuid():N}.fluid");
        string? playerRatesPath = null;
        Process? process = null;
        try
        {
            await File.WriteAllTextAsync(temporaryCase, JsonSerializer.Serialize(value, JsonOptions));
            if (_closing || _cancelRequested) return (string.Empty, string.Empty, 0);
            if (player && UsesSimulationTimeScale(value.Preset))
            {
                playerRatesPath = temporaryCase + ".rates";
                lock (_playerRatesLock)
                {
                    WritePlayerRatesFile(playerRatesPath, value.SmokeTimeScale, value.WaterTimeScale);
                    _activePlayerRatesPath = playerRatesPath;
                }
                // An edit may arrive while the temporary case is being written.
                // Publish the current pair after registering the sidecar.
                UpdateActivePlayerRates();
            }

            var info = new ProcessStartInfo(executable)
            {
                WorkingDirectory = root,
                UseShellExecute = false,
                RedirectStandardOutput = true,
                RedirectStandardError = true,
                CreateNoWindow = true,
            };
            if (!player) info.ArgumentList.Add("fluid");
            info.ArgumentList.Add(player ? "--fluid-case" : "--case");
            info.ArgumentList.Add(temporaryCase);
            if (playerRatesPath != null)
            {
                info.ArgumentList.Add("--fluid-rates-file");
                info.ArgumentList.Add(playerRatesPath);
            }
            if (!player)
            {
                info.ArgumentList.Add("--frame");
                info.ArgumentList.Add(frame.ToString(CultureInfo.InvariantCulture));
            }
            if (outputCache != null)
            {
                info.ArgumentList.Add("--out");
                info.ArgumentList.Add(outputCache);
            }

            if (_closing || _cancelRequested) return (string.Empty, string.Empty, 0);
            process = Process.Start(info) ?? throw new InvalidOperationException("Could not start primal-engine.");
            _process = process;
            var stdoutTask = player ? ReadTailAsync(process.StandardOutput) : process.StandardOutput.ReadToEndAsync();
            var stderrTask = ReadTailAsync(process.StandardError);
            await process.WaitForExitAsync();
            return (await stdoutTask, await stderrTask, process.ExitCode);
        }
        finally
        {
            if (process != null)
            {
                try { if (!process.HasExited) process.Kill(entireProcessTree: true); } catch { }
                process.Dispose();
                if (ReferenceEquals(_process, process)) _process = null;
            }
            if (playerRatesPath != null)
                CleanupPlayerRatesFile(playerRatesPath);
            try { File.Delete(temporaryCase); } catch { }
        }
    }

    private static bool UsesSimulationTimeScale(string preset) =>
        preset is "smoke" or "explosion" or "pour" or "dam-break" or "fountain" or "coupled" or "ocean";

    private void UpdateActivePlayerRates()
    {
        if (_applyingCase) return;
        lock (_playerRatesLock)
        {
            if (_activePlayerRatesPath == null ||
                !TryParseTimeScale(_smokeTimeScale.Text, out var smoke) ||
                !TryParseTimeScale(_waterTimeScale.Text, out var water)) return;
            try { WritePlayerRatesFile(_activePlayerRatesPath, smoke, water); }
            catch (Exception ex)
            {
                if (!_closing) _status.Text = $"Could not update live fluid simulation speeds: {ex.Message}";
            }
        }
    }

    private static bool TryParseTimeScale(string? text, out float value) =>
        float.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out value) &&
        float.IsFinite(value) && value >= 0 && value <= 4;

    private static void WritePlayerRatesFile(string path, float smoke, float water)
    {
        var temporary = path + ".tmp";
        try
        {
            File.WriteAllText(temporary, string.Create(CultureInfo.InvariantCulture, $"{smoke:R} {water:R}\n"));
            File.Move(temporary, path, overwrite: true);
        }
        finally { TryDelete(temporary); }
    }

    private void CleanupPlayerRatesFile(string path)
    {
        lock (_playerRatesLock)
        {
            if (_activePlayerRatesPath == path) _activePlayerRatesPath = null;
            TryDelete(path);
            TryDelete(path + ".tmp");
        }
    }

    private static void TryDelete(string path)
    {
        try { File.Delete(path); } catch { }
    }

    private static async Task<string> ReadTailAsync(StreamReader stream)
    {
        char[] chunk = new char[4096];
        string tail = "";
        int count;
        while ((count = await stream.ReadAsync(chunk.AsMemory())) > 0)
        {
            tail += new string(chunk, 0, count);
            if (tail.Length > 8192) tail = tail[^8192..];
        }
        return tail;
    }

    private static FluidCase CopyCase(FluidCase value) =>
        JsonSerializer.Deserialize<FluidCase>(JsonSerializer.Serialize(value, JsonOptions), JsonOptions) ?? new FluidCase();

    private static string ErrorText(string stdout, string stderr, int exitCode)
    {
        try
        {
            using var document = JsonDocument.Parse(stdout);
            var root = document.RootElement;
            if (root.TryGetProperty("error", out var error))
            {
                if (error.ValueKind == JsonValueKind.Object && error.TryGetProperty("message", out var message))
                    return message.GetString() ?? message.ToString();
                return error.ToString();
            }
        }
        catch { }
        return string.IsNullOrWhiteSpace(stderr) ? $"primal-engine exited with code {exitCode}." : stderr.Trim();
    }

    private static bool ReplayMatches(string bakedJson, string replayJson, out int compared)
    {
        compared = 0;
        try
        {
            using var bakedDoc = JsonDocument.Parse(bakedJson);
            using var replayDoc = JsonDocument.Parse(replayJson);
            var bakedData = bakedDoc.RootElement.GetProperty("data");
            var replayData = replayDoc.RootElement.GetProperty("data");
            var bakedPoints = bakedData.GetProperty("points").EnumerateArray().ToArray();
            var replayPoints = replayData.GetProperty("points").EnumerateArray().ToArray();
            if (bakedPoints.Length != replayPoints.Length) return false;
            for (var i = 0; i < bakedPoints.Length; ++i)
            {
                var a = bakedPoints[i].EnumerateArray().Select(x => x.GetDouble()).ToArray();
                var b = replayPoints[i].EnumerateArray().Select(x => x.GetDouble()).ToArray();
                if (a.Length != 3 || b.Length != 3) return false;
                for (var axis = 0; axis < 3; ++axis)
                    if (Math.Abs(a[axis] - b[axis]) > 1e-5) return false;
                compared++;
            }
            return compared > 0;
        }
        catch { return false; }
    }

    private bool ShowResult(string stdout, string? outputCache)
    {
        using var document = JsonDocument.Parse(stdout);
        var root = document.RootElement;
        if (root.TryGetProperty("ok", out var ok) && !ok.GetBoolean())
        {
            _status.Text = ErrorText(stdout, "", 2);
            return false;
        }
        var data = root.TryGetProperty("data", out var payload) ? payload : root;
        var rows = new List<string>();
        var projectedPoints = new List<double[]>();
        if (data.TryGetProperty("points", out var points) && points.ValueKind == JsonValueKind.Array)
        {
            var index = 0;
            foreach (var point in points.EnumerateArray())
            {
                var coordinates = point.EnumerateArray().Select(x => x.GetDouble()).ToArray();
                if (coordinates.Length >= 3)
                {
                    rows.Add(string.Create(CultureInfo.InvariantCulture,
                        $"P{index:D4}  ({coordinates[0]:F5}, {coordinates[1]:F5}, {coordinates[2]:F5}) m"));
                    projectedPoints.Add(coordinates);
                }
                index++;
            }
        }
        var slice = new List<double>();
        if (data.TryGetProperty("values", out var values) && values.ValueKind == JsonValueKind.Array)
        {
            var index = 0;
            foreach (var value in values.EnumerateArray())
            {
                slice.Add(value.GetDouble());
                rows.Add($"Value {index++:D4}  {value}");
            }
        }
        _preview.ItemsSource = rows;
        _projection.Points = projectedPoints;
        _projection.SetSlice(slice, data.TryGetProperty("sliceWidth", out var width) ? width.GetInt32() : 0);
        _previewTitle.Text = _projection.HasSlice ? "Volume cross-section (source X/Y)" : "Point projection (X/Z)";
        _projection.InvalidateVisual();
        var summary = new List<string>();
        foreach (var key in new[] { "id", "preset", "frame", "seconds", "simulationSeconds", "solverBackend", "solverDevice", "solverFallbackReason", "count", "surfaceVertices", "surfaceTriangles", "resolution", "peakDensityKgPerM3", "massKg", "massErrorFraction", "bodyRadiusM", "waterlineM", "densityRatio", "submergedFraction", "fieldName", "fieldUnit", "frames" })
            if (data.TryGetProperty(key, out var value)) summary.Add($"{key}: {value}");
        if (outputCache != null) summary.Add($"cache: {outputCache}");
        _status.Text = rows.Count == 0
            ? "Command completed, but no point or grid values were returned."
            : string.Join("    ·    ", summary);
        return rows.Count > 0;
    }

    private static bool TryFindTool(string root, string tool, out string executable)
    {
        var name = OperatingSystem.IsWindows() ? tool + ".exe" : tool;
        var folders = new[]
        {
            "Darwin/Debug", "Darwin/DebugEditor", "Darwin/DebugVulkan", "Darwin/Release", "Darwin/ReleaseEditor",
            "Windows/Debug", "Windows/DebugEditor", "Windows/Release", "Linux/Debug", "Linux/DebugEditor", "Linux/Release",
        };
        foreach (var folder in folders)
        {
            var candidate = Path.Combine(root, folder, name);
            if (!File.Exists(candidate)) continue;
            executable = candidate;
            return true;
        }
        executable = "";
        return false;
    }

    private void StopProcess()
    {
        if (_busy) _cancelRequested = true;
        try
        {
            if (_process is { HasExited: false })
            {
                _process.Kill(entireProcessTree: true);
            }
        }
        catch { }
        if (!_closing) _status.Text = "Cancellation requested.";
    }

    private static float ParseFloat(string? value, float fallback) =>
        float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out var parsed) && float.IsFinite(parsed)
            ? parsed : fallback;

    private static bool TryParsePositive(string? value, out float parsed) =>
        float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) &&
        float.IsFinite(parsed) && parsed > 0;

    private static bool TryParseFiniteFloat(string? value, out float parsed) =>
        float.TryParse(value, NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && float.IsFinite(parsed);

    private static FluidCase NewDemoCase() => new()
    {
        Preset = "explosion",
        SmokeExtinctionM2PerKg = 22,
        LiquidBasinHalfWidthMeters = 0.60f,
        LiquidBlockSize = 12,
        LiquidSeedLayout = "drop-impact",
        LiquidParticleSpacingMeters = 0.028f,
        LiquidPoolDepthMeters = 0.082f,
        LiquidDropRadiusMeters = 0.175f,
        LiquidImpactSpeedMetersPerSecond = 3.15f,
        LiquidInitialVelocityMetersPerSecond = 0.25f,
        LiquidSurfaceCellSizeMeters = 0.014f,
        LiquidSurfaceSupportRadiusMeters = 0.074f,
        LiquidSurfaceIsoValue = 0.65f,
    };

    private sealed record FluidCase
    {
        public int SchemaVersion { get; set; } = 1;
        public string Id { get; set; } = Guid.NewGuid().ToString("N");
        [JsonExtensionData]
        public Dictionary<string, JsonElement>? Extra { get; set; }
        public string SolverBackend { get; set; } = "cpu";
        public string Preset { get; set; } = "smoke";
        public float Fps { get; set; } = 30;
        public string Cache { get; set; } = "";
        public string UpAxis { get; set; } = "Y";
        public float MetersPerUnit { get; set; } = 1;
        public bool Obstacle { get; set; }
        public float DensityRatio { get; set; } = 0.5f;
        public float LiquidBasinHalfWidthMeters { get; set; } = 1.0f;
        public int LiquidBlockSize { get; set; } = 3;
        public string LiquidSeedLayout { get; set; } = "block";
        public float LiquidPoolRadiusMeters { get; set; } = 0.48f;
        public float LiquidPoolDepthMeters { get; set; } = 0.105f;
        public float LiquidDropRadiusMeters { get; set; } = 0.14f;
        public float LiquidImpactSpeedMetersPerSecond { get; set; } = 1.2f;
        public float LiquidParticleSpacingMeters { get; set; } = 0.08f;
        public float LiquidInitialVelocityMetersPerSecond { get; set; } = 0.7f;
        public float LiquidSurfaceCellSizeMeters { get; set; } = 0.04f;
        public float LiquidSurfaceSupportRadiusMeters { get; set; } = 0.14f;
        public float LiquidSurfaceIsoValue { get; set; } = 0.65f;
        public string SmokeStyle { get; set; } = "mushroom";
        public float SmokeExtinctionM2PerKg { get; set; } = 8;
        public float SmokeTimeScale { get; set; } = 1;
        public float WaterTimeScale { get; set; } = 1;
        public float FlowMetersPerSecond { get; set; } = 0.15f;
        public string FieldName { get; set; } = "";
        public string FieldUnit { get; set; } = "";
    }
}

internal sealed class FluidPointProjection : Control
{
    private static readonly IBrush[] Grays = Enumerable.Range(0, 256)
        .Select(i => (IBrush)new SolidColorBrush(Color.FromRgb((byte)i,(byte)i,(byte)i))).ToArray();
    private byte[] _slice = Array.Empty<byte>();
    private int _sliceWidth;
    public bool HasSlice => _slice.Length > 0;
    public IReadOnlyList<double[]> Points { get; set; } = Array.Empty<double[]>();

    public void SetSlice(IReadOnlyList<double> values, int width)
    {
        _slice = Array.Empty<byte>();
        if (width <= 0 || values.Count == 0 || values.Count % width != 0) return;
        _sliceWidth = width;
        var low = Math.Min(0, values.Min());
        var range = Math.Max(1e-12, values.Max() - low);
        _slice = values.Select(v => (byte)Math.Clamp((v - low) * 255 / range, 0, 255)).ToArray();
    }

    public override void Render(DrawingContext context)
    {
        base.Render(context);
        var bounds = Bounds;
        if (bounds.Width <= 2 || bounds.Height <= 2) return;
        var background = new SolidColorBrush(Color.FromRgb(24, 29, 37));
        var border = new Pen(new SolidColorBrush(Color.FromRgb(75, 86, 101)), 1);
        context.DrawRectangle(background, border, new Rect(bounds.Size));
        if (HasSlice)
        {
            var sliceHeight = _slice.Length / _sliceWidth;
            var cell = Math.Min((bounds.Width - 2) / _sliceWidth, (bounds.Height - 2) / sliceHeight);
            var left = (bounds.Width - _sliceWidth * cell) / 2;
            var top = (bounds.Height - sliceHeight * cell) / 2;
            for (var i = 0; i < _slice.Length; ++i)
                context.FillRectangle(Grays[_slice[i]], new Rect(left + (i % _sliceWidth) * cell,
                    top + (sliceHeight - 1 - i / _sliceWidth) * cell, cell, cell));
            return;
        }
        if (Points.Count == 0) return;

        var valid = Points.Where(p => p.Length >= 3 && double.IsFinite(p[0]) && double.IsFinite(p[2])).ToArray();
        if (valid.Length == 0) return;
        var minX = valid.Min(p => p[0]);
        var maxX = valid.Max(p => p[0]);
        var minZ = valid.Min(p => p[2]);
        var maxZ = valid.Max(p => p[2]);
        if (maxX - minX < 1e-8) { minX -= 0.5; maxX += 0.5; }
        if (maxZ - minZ < 1e-8) { minZ -= 0.5; maxZ += 0.5; }
        const double margin = 12;
        var width = Math.Max(1, bounds.Width - margin * 2);
        var height = Math.Max(1, bounds.Height - margin * 2);
        var brush = new SolidColorBrush(Color.FromRgb(69, 193, 255));
        var pointPen = new Pen(brush, 0.5);
        foreach (var point in valid.Take(4096))
        {
            var x = margin + (point[0] - minX) / (maxX - minX) * width;
            var y = bounds.Height - margin - (point[2] - minZ) / (maxZ - minZ) * height;
            context.DrawEllipse(brush, pointPen, new Point(x, y), 2.2, 2.2);
        }
    }
}
